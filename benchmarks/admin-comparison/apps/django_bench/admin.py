"""The Django admin of the shared models; every non-default option is in ``apps/CONFIG.md``."""

from __future__ import annotations

from apps.django_bench.models import Movement, Product, Supplier, Warehouse
from django.contrib import admin


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("id", "sku", "name", "price", "created_on", "supplier")
    list_select_related = ("supplier",)
    ordering = ("id",)
    search_fields = ("name__ilike",)
    list_filter = ("supplier", "created_on")
    list_per_page = 25
    show_full_result_count = False
    autocomplete_fields = ("supplier",)


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("id", "name", "country")
    search_fields = ("name",)  # needed by the product form's supplier autocomplete


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("id", "name", "city")


@admin.register(Movement)
class MovementAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("id", "reference", "quantity", "product")
    raw_id_fields = ("product",)
