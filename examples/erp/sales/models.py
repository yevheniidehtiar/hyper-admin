import enum
from datetime import date, datetime, timezone
from typing import Any

from sqlmodel import Field, Relationship, SQLModel

from examples.erp.contacts.models import Contact
from hyperadmin import gettext_lazy as _


def _sent_tone(row: Any) -> tuple[str, str] | str:
    """A Sent invoice whose due date has passed reads "Overdue" (danger tone)."""
    due = row.get("date_due") if row is not None else None
    if isinstance(due, date) and due < datetime.now(tz=timezone.utc).date():
        return (_("Overdue"), "danger")
    return "info"


class InvoiceStatus(str, enum.Enum):
    DRAFT = "Draft"
    SENT = "Sent"
    PAID = "Paid"
    CANCELLED = "Cancelled"

    # Pill tones in lists (see ``ha_pill``): member name to a tone or a row callable.
    __ha_tones__ = {"DRAFT": "", "SENT": _sent_tone, "PAID": "success", "CANCELLED": "danger"}  # noqa: RUF012


class Invoice(SQLModel, table=True):
    __tablename__ = "erp_invoices"  # type: ignore

    id: int | None = Field(default=None, primary_key=True)
    number: str = Field(index=True, unique=True)
    date_issued: date
    date_due: date
    status: InvoiceStatus = Field(default=InvoiceStatus.DRAFT)
    # Optimistic-concurrency token (InvoiceAdmin sets enforce_occ): every save bumps it,
    # and a save from a form loaded at an older version gets the conflict dialog. The
    # server default fills it for Core inserts that omit it (the bulk load-test seeder).
    version: int = Field(default=1, sa_column_kwargs={"server_default": "1"})

    customer_id: int = Field(foreign_key="erp_contacts.id")
    customer: Contact = Relationship(sa_relationship_kwargs={"lazy": "selectin"})

    items: list["InvoiceItem"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={"lazy": "selectin", "cascade": "all, delete-orphan"},
    )

    @property
    def total_amount(self) -> float:
        return round(sum(item.total_price for item in self.items), 2)

    def __str__(self) -> str:
        return f"Invoice {self.number}"


class InvoiceItem(SQLModel, table=True):
    __tablename__ = "erp_invoice_items"  # type: ignore

    id: int | None = Field(default=None, primary_key=True)
    invoice_id: int = Field(foreign_key="erp_invoices.id")
    description: str
    quantity: float
    unit_price: float

    invoice: Invoice = Relationship(back_populates="items")

    @property
    def total_price(self) -> float:
        return round(self.quantity * self.unit_price, 2)


class TaxRate(SQLModel, table=True):
    __tablename__ = "erp_tax_rates"  # type: ignore

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    rate: float

    def __str__(self) -> str:
        return self.name
