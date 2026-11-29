"""MySQL / MariaDB kitchen-sink models: one column of (almost) every type the dialect offers.

``Gadget`` holds the scalar column types, ``Document`` the text/binary/JSON/temporal ones,
and the rest cover keys and relations (composite primary key, self reference, many to
many, UUID primary key, natural string key). ``Gadget`` and ``Document`` are the ones to
look at in the UI; ``examples/mysql/probe.py`` requests every page of every model.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, time, timedelta  # noqa: TC003 (resolved at runtime)
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Interval,
    LargeBinary,
    Numeric,
    String,
    Table,
    Text,
    Uuid,
    text,
)
from sqlalchemy import Column as SAColumn
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Color(enum.Enum):
    RED = "red"
    GREEN = "green"
    BLUE = "blue"


class Size(enum.IntEnum):
    SMALL = 1
    MEDIUM = 2
    LARGE = 3


class Gadget(Base):
    """Numeric, boolean, enum and short-string columns."""

    __tablename__ = "gadget"

    id: Mapped[int] = mapped_column(
        mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column(String(80))
    # Integer family, signed and unsigned.
    tiny: Mapped[int] = mapped_column(mysql.TINYINT, default=1)
    tiny_u: Mapped[int] = mapped_column(mysql.TINYINT(unsigned=True), default=200)
    small: Mapped[int] = mapped_column(mysql.SMALLINT, default=-300)
    small_u: Mapped[int] = mapped_column(mysql.SMALLINT(unsigned=True), default=60000)
    medium: Mapped[int] = mapped_column(mysql.MEDIUMINT, default=-70000)
    medium_u: Mapped[int] = mapped_column(mysql.MEDIUMINT(unsigned=True), default=16000000)
    plain_int: Mapped[int] = mapped_column(Integer, default=-2_000_000_000)
    int_u: Mapped[int] = mapped_column(mysql.INTEGER(unsigned=True), default=4_000_000_000)
    big: Mapped[int] = mapped_column(mysql.BIGINT, default=-9_000_000_000_000)
    big_u: Mapped[int] = mapped_column(
        mysql.BIGINT(unsigned=True), default=18_000_000_000_000_000_000
    )
    # Booleans: BOOLEAN is TINYINT(1) on MySQL; BIT(1) is a different beast.
    flag: Mapped[bool] = mapped_column(Boolean, default=True)
    flag_null: Mapped[bool | None] = mapped_column(Boolean, default=None)
    bit_flag: Mapped[int | None] = mapped_column(mysql.BIT(1), default=None)
    bits: Mapped[int | None] = mapped_column(mysql.BIT(12), default=None)
    # Fixed and floating point. The MySQL DOUBLE, REAL and FLOAT(m, d) types return Decimal
    # unless asdecimal=False, and round it to 10 places: an edit would truncate the stored value.
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("9.99"))
    price_big: Mapped[Decimal] = mapped_column(
        mysql.DECIMAL(38, 10), default=Decimal("12345678.1234567891")
    )
    price_u: Mapped[Decimal | None] = mapped_column(
        mysql.DECIMAL(8, 3, unsigned=True), default=None
    )
    ratio_f: Mapped[float] = mapped_column(Float, default=0.5)
    ratio_d: Mapped[float] = mapped_column(mysql.DOUBLE(asdecimal=False), default=3.141592653589793)
    ratio_r: Mapped[float | None] = mapped_column(mysql.REAL(asdecimal=False), default=None)
    ratio_p: Mapped[float | None] = mapped_column(mysql.FLOAT(8, 3, asdecimal=False), default=None)
    # Enumerations: Python enums, a native MySQL ENUM, and a SET.
    color: Mapped[Color] = mapped_column(SAEnum(Color, native_enum=True), default=Color.RED)
    size: Mapped[Size] = mapped_column(
        SAEnum(Size, native_enum=False, length=10), default=Size.MEDIUM
    )
    raw_enum: Mapped[str] = mapped_column(mysql.ENUM("a", "b", "c"), default="a")
    tags: Mapped[str | None] = mapped_column(mysql.SET("x", "y", "z"), default=None)
    # Short strings of every flavour.
    code: Mapped[str] = mapped_column(mysql.CHAR(8), default="ABC")
    short: Mapped[str | None] = mapped_column(mysql.VARCHAR(10), default=None)
    national: Mapped[str | None] = mapped_column(mysql.NVARCHAR(40), default=None)
    national_char: Mapped[str | None] = mapped_column(mysql.NCHAR(6), default=None)
    ci_name: Mapped[str | None] = mapped_column(
        String(40, collation="utf8mb4_general_ci"), default=None
    )
    sku: Mapped[uuid.UUID] = mapped_column(Uuid, default=uuid.uuid4, unique=True)
    sku_char: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True, native_uuid=False), default=None
    )
    # Generated column (read-only) and a server default.
    name_len: Mapped[int | None] = mapped_column(
        Integer, Computed("CHAR_LENGTH(`name`)", persisted=True)
    )
    stock: Mapped[int] = mapped_column(Integer, server_default=text("7"))
    created_at: Mapped[datetime] = mapped_column(
        mysql.DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        mysql.TIMESTAMP(fsp=6),
        server_default=text("CURRENT_TIMESTAMP(6)"),
        server_onupdate=text("CURRENT_TIMESTAMP(6)"),
    )

    __table_args__ = (Index("ix_gadget_name", "name"),)

    def __str__(self) -> str:
        return self.name


class Document(Base):
    """Text, binary, JSON and temporal columns."""

    __tablename__ = "document"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("account.id"), default=None)
    # Text sizes.
    body_tiny: Mapped[str | None] = mapped_column(mysql.TINYTEXT, default=None)
    body: Mapped[str | None] = mapped_column(Text, default=None)
    body_medium: Mapped[str | None] = mapped_column(mysql.MEDIUMTEXT, default=None)
    body_long: Mapped[str | None] = mapped_column(mysql.LONGTEXT, default=None)
    # Binary: fixed, variable and the BLOB sizes.
    sig: Mapped[bytes | None] = mapped_column(mysql.BINARY(16), default=None)
    digest: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(64), default=None)
    blob_tiny: Mapped[bytes | None] = mapped_column(mysql.TINYBLOB, default=None)
    blob: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)
    blob_medium: Mapped[bytes | None] = mapped_column(mysql.MEDIUMBLOB, default=None)
    blob_long: Mapped[bytes | None] = mapped_column(mysql.LONGBLOB, default=None)
    # JSON, plain and generic.
    meta: Mapped[dict[str, Any] | None] = mapped_column(mysql.JSON, default=None)
    meta_generic: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    items: Mapped[list[Any] | None] = mapped_column(JSON, default=None)
    # Temporal: every precision and the odd one out (YEAR).
    day: Mapped[date | None] = mapped_column(mysql.DATE, default=None)
    at: Mapped[time | None] = mapped_column(mysql.TIME, default=None)
    at_fsp: Mapped[time | None] = mapped_column(mysql.TIME(fsp=6), default=None)
    seen: Mapped[datetime | None] = mapped_column(mysql.DATETIME, default=None)
    seen_fsp: Mapped[datetime | None] = mapped_column(mysql.DATETIME(fsp=6), default=None)
    seen_tz: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    stamp: Mapped[datetime | None] = mapped_column(mysql.TIMESTAMP, default=None)
    year: Mapped[int | None] = mapped_column(mysql.YEAR, default=None)
    ttl: Mapped[timedelta | None] = mapped_column(Interval, default=None)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    # Utf8mb4 only: emoji and astral-plane characters round-trip.
    notes: Mapped[str | None] = mapped_column(String(255), default=None)

    owner: Mapped[Account | None] = relationship(back_populates="documents")
    labels: Mapped[list[Label]] = relationship(
        secondary="document_label", back_populates="documents"
    )

    __table_args__ = (
        Index("ft_document_body", "body", mysql_prefix="FULLTEXT"),
        {"mysql_engine": "InnoDB"},
    )

    def __str__(self) -> str:
        return self.title


class Account(Base):
    """UUID primary key stored as CHAR(32)."""

    __tablename__ = "account"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(120), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(128), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP"))

    documents: Mapped[list[Document]] = relationship(back_populates="owner")

    def __str__(self) -> str:
        return self.email


class Label(Base):
    """Natural string primary key, many to many with documents."""

    __tablename__ = "label"

    slug: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(80))

    documents: Mapped[list[Document]] = relationship(
        secondary="document_label", back_populates="labels"
    )

    def __str__(self) -> str:
        return self.title


document_label = Table(
    "document_label",
    Base.metadata,
    SAColumn("document_id", ForeignKey("document.id", ondelete="CASCADE"), primary_key=True),
    SAColumn("label_slug", ForeignKey("label.slug", ondelete="CASCADE"), primary_key=True),
)


class Category(Base):
    """Self-referencing tree."""

    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("category.id", ondelete="SET NULL"), default=None
    )

    parent: Mapped[Category | None] = relationship(
        remote_side="Category.id", back_populates="children"
    )
    children: Mapped[list[Category]] = relationship(back_populates="parent")

    def __str__(self) -> str:
        return self.name


class Membership(Base):
    """Composite primary key: registers as list-only."""

    __tablename__ = "membership"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"), primary_key=True)
    label_slug: Mapped[str] = mapped_column(ForeignKey("label.slug"), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), default="member")
    joined_on: Mapped[date] = mapped_column(mysql.DATE, server_default=text("(CURRENT_DATE)"))
