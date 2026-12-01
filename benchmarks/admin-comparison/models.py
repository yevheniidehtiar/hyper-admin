"""The shared schema every contender of the admin comparison runs on.

Plain SQLAlchemy 2.0 models (``DeclarativeBase``), no admin import, so every tool mounts the
same tables. The shape follows ``tests/e2e/apps/scalability_models.py``:

* ``Warehouse`` - 5 rows. A foreign key to a small table.
* ``Supplier`` - 600 rows. A foreign key to a table too large to list in one ``<select>``.
* ``Product`` - the main table (``--rows``, 1,000,000 by default). The benchmark lists,
  sorts, searches, filters, opens, edits, creates and deletes these.
* ``Movement`` - a quarter of the product count, each pointing at a product.

The indexes are part of the method (``docs/specs/admin-comparison-benchmark.md``): every
contender gets exactly :data:`INDEXES`. ``Product.price`` is deliberately left without an
index: it is the "sort by an unindexed column" function.

A product's SKU and name are a function of its primary key (:func:`sku_for`,
:func:`name_for`), so the load script can name, find and re-save a seeded row without
reading the database first.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal  # noqa: TC003 - SQLAlchemy resolves Mapped[...] at runtime

from sqlalchemy import Date, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

WAREHOUSES = 5
SUPPLIERS = 600
DEFAULT_PRODUCTS = 1_000_000
MOVEMENTS_PER_PRODUCT = 0.25

#: First and last day a seeded product can carry in ``created_on``.
FIRST_DAY = date(2020, 1, 1)
DAYS = 6 * 365

#: Words a product name is built from: ``"{adjective} {noun} {sku number}"``.
ADJECTIVES = (
    "Steel", "Oak", "Copper", "Glass", "Rubber", "Linen", "Cotton", "Brass",
    "Granite", "Maple", "Nickel", "Silk", "Bamboo", "Cedar", "Zinc", "Wool",
)  # fmt: skip
NOUNS = (
    "Bolt", "Hinge", "Bracket", "Valve", "Washer", "Clamp", "Spring", "Gasket",
    "Pulley", "Spindle", "Lever", "Socket", "Rivet", "Flange", "Coupling", "Bearing",
    "Nozzle", "Sprocket", "Shim", "Latch",
)  # fmt: skip


class Base(DeclarativeBase):
    pass


class Warehouse(Base):
    __tablename__ = "warehouse"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    city: Mapped[str] = mapped_column(String(40), default="")

    def __str__(self) -> str:
        return self.name


class Supplier(Base):
    __tablename__ = "supplier"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    country: Mapped[str] = mapped_column(String(2), default="")

    def __str__(self) -> str:
        return self.name


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (
        # Substring search (``ILIKE '%term%'``) on ``name``: a B-tree cannot serve it.
        Index(
            "ix_product_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    stock: Mapped[int] = mapped_column(default=0)
    created_on: Mapped[date] = mapped_column(Date, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("supplier.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)

    supplier: Mapped[Supplier] = relationship()
    warehouse: Mapped[Warehouse] = relationship()

    def __str__(self) -> str:
        return self.sku


class Movement(Base):
    __tablename__ = "movement"

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[int] = mapped_column(default=1)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)

    product: Mapped[Product] = relationship()

    def __str__(self) -> str:
        return self.reference


TABLES = (Warehouse, Supplier, Product, Movement)

#: Every index of the four tables besides the primary keys, as the method document lists them.
INDEXES = frozenset(
    {
        "ix_product_sku",  # unique: sort by an indexed column
        "ix_product_name_trgm",  # pg_trgm GIN: substring search
        "ix_product_created_on",  # date-range filter
        "ix_product_supplier_id",  # foreign-key filter
        "ix_product_warehouse_id",
        "ix_movement_product_id",
    }
)


def sku_for(product_id: int) -> str:
    """The SKU of seeded product ``product_id`` (1-based primary key)."""
    return f"SKU-{product_id - 1:07d}"


def name_for(product_id: int) -> str:
    """The name of seeded product ``product_id``: two words and the SKU number."""
    seq = product_id - 1
    adjective = ADJECTIVES[seq % len(ADJECTIVES)]
    noun = NOUNS[(seq // len(ADJECTIVES)) % len(NOUNS)]
    return f"{adjective} {noun} {seq:07d}"


def movements_for(products: int) -> int:
    """How many movements the seed writes for ``products`` products."""
    return int(products * MOVEMENTS_PER_PRODUCT)
