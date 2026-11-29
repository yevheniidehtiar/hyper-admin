"""Explicit registration of the MySQL kitchen-sink models."""

from __future__ import annotations

from typing import ClassVar

from examples.mysql.models import Account, Category, Document, Gadget, Label, Membership
from hyperadmin.adapters.sqlalchemy import SQLAlchemyAdapter
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.registry import site


class GadgetAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    list_filter: ClassVar[list[str]] = ["color", "size", "flag"]
    search_fields: ClassVar[list[str]] = ["name", "code"]


class DocumentAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    list_filter: ClassVar[list[str]] = ["published", "owner_id"]
    search_fields: ClassVar[list[str]] = ["title", "body"]


class AccountAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    search_fields: ClassVar[list[str]] = ["email"]


class LabelAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter


class CategoryAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter


class MembershipAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter


site.register(Gadget, GadgetAdmin)
site.register(Document, DocumentAdmin)
site.register(Account, AccountAdmin)
site.register(Label, LabelAdmin)
site.register(Category, CategoryAdmin)
site.register(Membership, MembershipAdmin)
