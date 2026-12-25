"""Update form rendering, submission and deletion."""

import logging
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy.exc import IntegrityError
from starlette.responses import RedirectResponse, Response

from hyperadmin.core.concurrency import StaleRecordError
from hyperadmin.core.display import get_display_name
from hyperadmin.core.schema import schema_for
from hyperadmin.views.dynamic.concurrency import VERSION_PARAM
from hyperadmin.views.dynamic.helpers import (
    _integrity_error_to_field_errors,
    _request_scoped,
)
from hyperadmin.views.dynamic.inline import InlineViewMixin
from hyperadmin.views.dynamic.relations import RelationViewMixin
from hyperadmin.views.forms import (
    ImagePreviewWidget,
    InlineFormset,
    PydanticForm,
)
from hyperadmin.views.htmx import HtmxTemplateResponse
from hyperadmin.views.uploads import download_name
from hyperadmin.views.urls import admin_url_for

logger = logging.getLogger(__name__)


class UpdateViewMixin(RelationViewMixin, InlineViewMixin):
    """Update form rendering, submission and deletion."""

    def _show_current_images(
        self, request: Request, item_id: Any, form: PydanticForm, item: Any
    ) -> None:
        """Give each image widget the stored file's name and 200x200 thumbnail URL."""
        widgets: dict[str, ImagePreviewWidget] = {}
        stored: dict[str, str] = {}
        for field in form.fields:
            val = getattr(item, field.name, None)
            if isinstance(field.widget, ImagePreviewWidget) and val:
                widgets[field.name] = field.widget
                stored[field.name] = val.name if hasattr(val, "name") else str(val)
        urls = self._thumbnail_urls(request, item_id, stored, "detail", set(stored))
        for name, widget in widgets.items():
            widget.current_file = download_name(stored[name])
            widget.thumbnail_url = urls.get(name)

    @_request_scoped
    async def update_form_view(
        self,
        request: Request,
        item_id: Any,
        values: dict | None = None,
        errors: dict | None = None,
        status_code: int = 200,
        inline_formsets: list[InlineFormset] | None = None,
        version: str | None = None,
    ) -> Response:
        """Renders the update form, optionally pre-filled with submitted values and errors.

        ``version`` is the ``__version`` the user's form was loaded with: a validation
        re-render keeps it, so a later conflict is still detected against that copy.
        """
        pk = self._resolve_pk(item_id)
        await self._check_permission(request, "change")
        item = await self._get_or_404(pk)
        await self._check_object_permission(request, item, "change")

        initial_values = self._stored_values(item)

        # Override with re-submitted values on validation failure
        if values:
            initial_values.update(values)

        # Sensitive fields are write-only: never render their stored value.
        initial_values = self._without_sensitive(initial_values)
        if values:
            values = self._without_sensitive(values)

        readonly = self._readonly_fields(request, item)
        relation_widgets = await self._build_relation_widgets(
            request=request,
            field_names=self.form_include or [],
            selected_values=initial_values,
            readonly=readonly,
        )
        form = PydanticForm(
            self.model,
            widgets=relation_widgets,
            include=self.form_include,
            exclude=self._form_exclude(self._opaque_sensitive_fields, readonly),
            readonly=readonly,
            initial=initial_values,
            fieldsets=getattr(self.options, "fieldsets", None) or None,
            form_layout=getattr(self.options, "form_layout", None),
            form_fields=getattr(self.options, "form_fields", None) or None,
            **self._form_pk_kwargs(create=False),
        )

        self._show_current_images(request, item_id, form, item)

        if errors:
            form.bind(values or {})
            norm_errors = {k: (v if isinstance(v, list) else [v]) for k, v in errors.items()}
            form.errors = norm_errors
            for f in form.fields:
                f.errors = norm_errors.get(f.name)

        # Build inline formsets from existing related data if not provided
        inlines_cfg = getattr(self.options, "inlines", [])
        if inline_formsets is None and inlines_cfg:
            existing_data: dict[str, list[Any]] = {}
            for spec in getattr(self.options, "inlines", []):
                prefix = spec.model_name
                related = await self.adapter.get_related(pk=pk, field=spec.relationship_name)
                if related:
                    existing_data[prefix] = list(related)
            inline_formsets = self._build_inline_formsets(existing_data, request=request)

        is_htmx = request.headers.get("hx-request") is not None
        context = {
            "request": request,
            "pk_attr": self.pk.attr,
            "model_name": self.model.__name__,
            **self._verbose_labels(),
            "item": item,
            "item_name": get_display_name(item),
            "form": form,
            "values": values or initial_values,
            "errors": errors or {},
            "inline_formsets": inline_formsets or [],
            "version_param": VERSION_PARAM,
            "version_token": version or self._occ_token(item),
            "warn_unsaved_changes": getattr(self.options, "warn_unsaved_changes", True),
            # View / Delete live outside form_body, which is all HTMX re-renders.
            **({} if is_htmx else await self._record_actions(request)),
            # Legacy keys for compatibility
            "fields": list(schema_for(self.model).model_fields.keys()),
        }
        template_name = self._get_template_name("update")
        return HtmxTemplateResponse(self.templates).render(
            template_name=template_name,
            context=context,
            request=request,
            block="form_body",
            status_code=status_code,
        )

    async def _update_with_hooks(
        self, pk: Any, update_data: dict[str, Any], expected_version: str | None
    ) -> None:
        """Run the adapter update between the ``on_before_update`` / ``on_after_update`` hooks."""
        self._fire_hook("on_before_update", pk=pk, data=update_data)
        updated = await self.adapter.update(
            pk=pk, data=update_data, **self._occ_kwargs(expected_version)
        )
        self._fire_hook("on_after_update", instance=updated)

    async def _validate_update_inlines(
        self, form_data: Any, pk: Any
    ) -> tuple[list[InlineFormset], list[tuple[InlineFormset, list[dict]]], bool]:
        """Validate each inline formset of the edit form against its stored children.

        Returns the formsets, the (formset, valid rows) pairs to persist, and
        whether any row failed validation.
        """
        inline_formsets: list[InlineFormset] = []
        inline_valid_data: list[tuple[InlineFormset, list[dict]]] = []
        has_inline_errors = False
        for spec in getattr(self.options, "inlines", []):
            formset = self._inline_formset(spec)
            await self._load_inline_readonly(formset, pk)
            rows_data = formset.extract_submitted_data(form_data)
            await self._keep_stored_inline_secrets(formset, rows_data, pk)
            valid_rows, row_errors = formset.validate_rows(rows_data, parent_pk=pk)
            if row_errors:
                has_inline_errors = True
                formset.rebuild_from_submitted(form_data)
            inline_formsets.append(formset)
            inline_valid_data.append((formset, valid_rows))
        return inline_formsets, inline_valid_data, has_inline_errors

    @_request_scoped
    async def update_view(self, request: Request, item_id: Any) -> Response:
        """Handles form submission for updating an item."""
        pk = self._resolve_pk(item_id)
        await self._check_permission(request, "change")
        existing = await self._get_or_404(pk)
        await self._check_object_permission(request, existing, "change")
        form_data = await request.form()
        expected_version = self._expected_version(form_data)

        readonly = self._readonly_fields(request, existing)
        stored = self._stored_values(existing)
        relation_widgets = await self._build_relation_widgets(
            request=request,
            field_names=self.form_include or [],
            # A read-only relation is labelled from its stored key.
            selected_values=stored if readonly else None,
            readonly=readonly,
        )
        form = PydanticForm(
            self.model,
            widgets=relation_widgets,
            include=self.form_include,
            exclude=self._form_exclude(self._opaque_sensitive_fields, readonly),
            readonly=readonly,
            # The stored values let an untouched datetime keep its exact value.
            initial=self._without_sensitive(stored),
            fieldsets=getattr(self.options, "fieldsets", None) or None,
            form_layout=getattr(self.options, "form_layout", None),
            form_fields=getattr(self.options, "form_fields", None) or None,
            **self._form_pk_kwargs(create=False),
            **self._form_datetime_kwargs(request),
        )
        data = self._extract_form_data(form_data, form)
        file_uploads = self._pop_file_uploads(data, form)
        self._keep_stored_secrets(data, existing)
        # The pk is not an input on the edit form: a natural key must still
        # validate, so it is seeded from the stored row (and dropped again below).
        data.setdefault(self.pk.attr, self.pk.value_of(existing))
        # Read-only fields validate with their stored value (and are never written).
        # Files are not inputs of the model schema, so there is nothing to seed.
        files = self._get_file_fields() if readonly else set()
        data.update({k: stored[k] for k in readonly - files if k in stored})

        form.bind(data)
        instance, errs = form.validate(data)

        inline_formsets, inline_valid_data, has_inline_errors = await self._validate_update_inlines(
            form_data, pk
        )

        if errs or has_inline_errors:
            self._fire_validation_error(form)
            legacy_errs = {k: v[0] for k, v in errs.items() if v} if errs else {}
            for formset in inline_formsets:
                if not formset.errors:
                    formset.rebuild_from_submitted(form_data)
            return await self.update_form_view(
                request,
                item_id=pk,
                values=data,
                errors=legacy_errs,
                status_code=422,
                inline_formsets=inline_formsets,
                version=expected_version,
            )

        if not instance:
            return await self.update_form_view(
                request,
                item_id=pk,
                values=data,
                errors={},
                status_code=422,
                version=expected_version,
            )

        # Ownership and inline-model permissions are checked before any write.
        await self._authorize_inline_rows(request, inline_valid_data, parent_pk=pk)

        # References must point at rows the target admin's get_queryset exposes.
        hidden_refs = await self._hidden_reference_errors(
            instance.model_dump(exclude_none=True, exclude=set(readonly))
        )
        if hidden_refs:
            return await self.update_form_view(
                request,
                item_id=pk,
                values=data,
                errors=hidden_refs,
                status_code=422,
                version=expected_version,
            )

        # The pk is immutable: never write it, not even a default_factory value
        # (a fresh uuid4) that validation filled in. Auto-now fields are not
        # rendered; validation re-ran their default factory, so writing them
        # would overwrite the stored timestamp on every edit.
        update_data = instance.model_dump(
            exclude_none=True, exclude=set(form.auto_now_field_names | readonly)
        )
        update_data.pop(self.pk.attr, None)
        update_data.update(file_uploads)
        try:
            await self._update_with_hooks(pk, update_data, expected_version)
        except StaleRecordError as exc:
            current = await self.adapter.get(pk=pk)
            return self._conflict_response(request, exc, update_data, current, item_id=pk)
        except IntegrityError as exc:
            logger.exception("IntegrityError during update")
            field_errors = _integrity_error_to_field_errors(exc)
            return await self.update_form_view(
                request,
                item_id=pk,
                values=data,
                errors=field_errors,
                status_code=422,
                version=expected_version,
            )

        # Save inline rows
        await self._save_inline_rows(inline_valid_data, pk)

        redirect_url = admin_url_for(request, f"{self.model.__name__.lower()}-list")

        if "hx-request" in request.headers:
            return Response(status_code=200, headers={"HX-Redirect": str(redirect_url)})

        return RedirectResponse(url=redirect_url, status_code=303)

    @_request_scoped
    async def delete_action(self, request: Request, item_id: Any) -> Response:
        """Deletes an item."""
        pk = self._resolve_pk(item_id)
        await self._check_permission(request, "delete")
        item = await self._get_or_404(pk)

        await self._check_object_permission(request, item, "delete")

        file_paths = self._collect_file_paths(item)
        try:
            self._fire_hook("on_before_delete", pk=pk)
            await self.adapter.delete(pk=pk)
            self._fire_hook("on_after_delete", pk=pk)
        except IntegrityError:
            # Still referenced by other rows (FK RESTRICT / NO ACTION); nothing was deleted.
            logger.info("Delete of %s %s blocked by referencing rows", self.model.__name__, pk)
            raise HTTPException(
                status_code=409,
                detail=f"This {self.model.__name__} cannot be deleted: other records still "
                "reference it.",
            ) from None
        self._remove_files(file_paths)

        redirect_url = admin_url_for(request, f"{self.model.__name__.lower()}-list")

        if "hx-request" in request.headers:
            return Response(status_code=200, headers={"HX-Redirect": str(redirect_url)})

        return RedirectResponse(url=redirect_url, status_code=303)
