"""Seed rows so every list page has data, including the awkward values."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from examples.mysql.models import (
    Account,
    Category,
    Color,
    Document,
    Gadget,
    Label,
    Membership,
    Size,
)


async def seed(engine: AsyncEngine) -> None:
    """Insert one of everything when the tables are empty."""
    async with AsyncSession(engine) as session:
        if (await session.execute(select(Account))).first():
            return
        ada = Account(email="ada@example.com", password_hash="pbkdf2$not-a-real-hash")  # noqa: S106
        bob = Account(email="bob@example.com")
        session.add_all([ada, bob])
        labels = [Label(slug="draft", title="Draft"), Label(slug="legal", title="Legal")]
        session.add_all(labels)
        root = Category(name="Root")
        session.add(root)
        await session.flush()
        session.add_all(
            [
                Category(name="Child A", parent_id=root.id),
                Category(name="Child B", parent_id=root.id),
                Membership(account_id=ada.id, label_slug="legal", role="owner"),
            ]
        )
        session.add_all(
            [
                Gadget(name="Widget"),
                Gadget(
                    name="Extremes ☃ 😀",
                    tiny=-128,
                    tiny_u=255,
                    small=-32768,
                    small_u=65535,
                    medium=-8388608,
                    medium_u=16777215,
                    plain_int=-2147483648,
                    int_u=4294967295,
                    big=-9223372036854775808,
                    big_u=18446744073709551615,
                    flag=False,
                    flag_null=True,
                    bit_flag=1,
                    bits=0b101010101010,
                    price=Decimal("99999999.99"),
                    price_big=Decimal("0.0000000001"),
                    price_u=Decimal("12345.678"),
                    ratio_f=1.5e10,
                    ratio_d=-2.5e-300,
                    ratio_r=0.25,
                    ratio_p=12345.678,
                    color=Color.BLUE,
                    size=Size.LARGE,
                    raw_enum="c",
                    tags="x,z",
                    code="ZZZZZZZZ",
                    short="ten chars!",
                    national="Ünïcödé",
                    national_char="日本語",
                    ci_name="Case Insensitive",
                    sku_char=uuid.UUID(int=42),
                ),
            ]
        )
        session.add_all(
            [
                Document(title="Empty"),
                Document(
                    title="Full ☃",
                    owner_id=ada.id,
                    body_tiny="tiny",
                    body="Full text body about gadgets.",
                    body_medium="m" * 70_000,
                    body_long="l" * 300_000,
                    sig=bytes(range(16)),
                    digest=b"\x00\xff" * 8,
                    blob_tiny=b"\x00\x01",
                    blob=b"\xde\xad\xbe\xef",
                    blob_medium=b"\x00" * 1000,
                    blob_long=b"\xff" * 5000,
                    meta={"a": 1, "nested": {"list": [1, 2, 3]}, "unicode": "☃"},
                    meta_generic={"k": "v"},
                    items=[1, "two", None, {"three": 3}],
                    day=date(2026, 2, 28),
                    at=time(23, 59, 59),
                    at_fsp=time(1, 2, 3, 456789),
                    seen=datetime(2026, 11, 29, 12, 0, 0),  # noqa: DTZ001
                    seen_fsp=datetime(2026, 11, 29, 12, 0, 0, 123456),  # noqa: DTZ001
                    seen_tz=datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc),
                    stamp=datetime(2026, 1, 1, 0, 0, 1),  # noqa: DTZ001
                    year=2026,
                    ttl=timedelta(days=2, hours=3, minutes=4, seconds=5),
                    published=True,
                    notes="emoji 😀 and astral 𝒜",  # noqa: RUF001
                ),
            ]
        )
        await session.flush()
        docs = (await session.execute(select(Document))).scalars().all()
        for doc in docs:
            await session.refresh(doc, ["labels"])
            doc.labels = labels
        await session.commit()
