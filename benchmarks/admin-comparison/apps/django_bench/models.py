"""The shared tables as Django models, the way ``manage.py inspectdb`` writes them.

``managed = False``: the seed (``seed.py``) owns the schema, and Django neither creates nor
migrates these tables. The indexes are declared to the letter of ``models.INDEXES`` so the
model says what the database holds; the seed checks the database itself before every run.

:class:`ILike` is the lookup the product search uses: ``name ILIKE '%term%'``, the SQL the
shared ``pg_trgm`` index serves (``apps/CONFIG.md`` says why the default ``icontains`` is not
used).
"""

from __future__ import annotations

from typing import Any

from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models.lookups import IContains


@models.CharField.register_lookup
class ILike(IContains):
    """``icontains`` written as ``ILIKE`` on the bare column, as the other contenders send it.

    Django's ``icontains`` on PostgreSQL is ``UPPER(name::text) LIKE UPPER(%term%)``, which an
    index on ``name`` cannot serve. Same matching rows, same escaping of ``%`` and ``_``.
    """

    # The backend casts only the lookups it knows by name, so the column stays bare.
    lookup_name = "ilike"

    def as_sql(self, compiler: Any, connection: Any) -> tuple[str, list[Any]]:
        lhs, lhs_params = self.process_lhs(compiler, connection)
        rhs, rhs_params = self.process_rhs(compiler, connection)  # '%term%', escaped
        return f"{lhs} ILIKE {rhs}", [*lhs_params, *rhs_params]


class Warehouse(models.Model):
    name = models.CharField(max_length=40)
    city = models.CharField(max_length=40)

    class Meta:
        managed = False
        db_table = "warehouse"

    def __str__(self) -> str:
        return self.name


class Supplier(models.Model):
    name = models.CharField(max_length=40)
    country = models.CharField(max_length=2)

    class Meta:
        managed = False
        db_table = "supplier"

    def __str__(self) -> str:
        return self.name


class Product(models.Model):
    sku = models.CharField(unique=True, max_length=20)  # ix_product_sku
    name = models.CharField(max_length=80)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.IntegerField()
    created_on = models.DateField()
    supplier = models.ForeignKey(Supplier, models.DO_NOTHING)  # ix_product_supplier_id
    warehouse = models.ForeignKey(Warehouse, models.DO_NOTHING)  # ix_product_warehouse_id

    class Meta:
        managed = False
        db_table = "product"
        indexes = (
            GinIndex(name="ix_product_name_trgm", fields=["name"], opclasses=["gin_trgm_ops"]),
            models.Index(name="ix_product_created_on", fields=["created_on"]),
        )

    def __str__(self) -> str:
        return self.sku


class Movement(models.Model):
    reference = models.CharField(max_length=20)
    quantity = models.IntegerField()
    product = models.ForeignKey(Product, models.DO_NOTHING)  # ix_movement_product_id

    class Meta:
        managed = False
        db_table = "movement"

    def __str__(self) -> str:
        return self.reference
