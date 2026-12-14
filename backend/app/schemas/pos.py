from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import ORM, In

Amount = Field(ge=0, le=10_000_000, decimal_places=2)


class Discount(In):
    type: Literal["amount", "percent"] = "amount"
    value: Decimal = Field(Decimal("0"), ge=0, le=10_000_000, decimal_places=2)

    @model_validator(mode="after")
    def _pct(self):
        if self.type == "percent" and self.value > 100:
            raise ValueError("Percent discount cannot exceed 100")
        return self


class CartLine(In):
    variant_id: int
    quantity: Decimal = Field(gt=0, le=10_000, decimal_places=3)
    discount: Discount | None = None


class QuoteIn(In):
    lines: list[CartLine] = Field(min_length=1, max_length=200)
    bill_discount: Discount | None = None


class PaymentIn(In):
    method: Literal["cash", "upi", "card"]
    amount: Decimal = Field(gt=0, le=10_000_000, decimal_places=2)
    reference: str = Field("", max_length=60)
    confirmed: bool = False  # cashier confirmed receipt in the UPI/card app; showing a QR is not payment


class CheckoutIn(QuoteIn):
    customer_id: int | None = None
    payments: list[PaymentIn] = Field(default_factory=list, max_length=10)
    idempotency_key: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class QuoteLine(ORM):
    variant_id: int
    sku: str
    name: str
    size: str
    color: str
    quantity: Decimal
    unit_price: Decimal
    mrp: Decimal
    line_discount: Decimal
    bill_discount_share: Decimal
    discount: Decimal
    net_amount: Decimal
    gst_rate: Decimal
    taxable_value: Decimal
    tax_amount: Decimal
    stock_qty: Decimal


class QuoteOut(ORM):
    lines: list[QuoteLine]
    item_count: Decimal
    subtotal: Decimal
    discount_total: Decimal
    discount_pct: Decimal
    taxable_total: Decimal
    cgst: Decimal
    sgst: Decimal
    net_total: Decimal
    round_off: Decimal
    total: Decimal
    errors: list[str]


class ReturnLineIn(In):
    sale_item_id: int
    quantity: Decimal = Field(gt=0, le=10_000, decimal_places=3)


class ReturnIn(In):
    items: list[ReturnLineIn] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=200)
    refund_method: Literal["cash", "upi", "card"] = "cash"
    refund_reference: str = Field("", max_length=60)


class ExchangeIn(In):
    return_items: list[ReturnLineIn] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=200)
    new_lines: list[CartLine] = Field(min_length=1, max_length=200)
    bill_discount: Discount | None = None
    payments: list[PaymentIn] = Field(default_factory=list, max_length=10)
    refund_method: Literal["cash", "upi", "card"] = "cash"
    idempotency_key: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class CustomerIn(In):
    phone: str = Field(pattern=r"^[6-9]\d{9}$")
    name: str = Field(min_length=1, max_length=120)
    email: str = Field("", max_length=120, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CustomerOut(ORM):
    id: int
    phone: str
    name: str
    email: str
    created_at: datetime


class CustomerListOut(CustomerOut):
    visits: int = 0
    total_spent: Decimal = Decimal("0")
    last_visit: datetime | None = None


class SaleItemOut(ORM):
    id: int
    variant_id: int
    sku: str
    name: str
    size: str
    color: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    net_amount: Decimal
    gst_rate: Decimal
    taxable_value: Decimal
    tax_amount: Decimal
    returned_qty: Decimal


class PaymentOut(ORM):
    id: int
    method: str
    amount: Decimal
    reference: str
    direction: str


class ReturnItemOut(ORM):
    id: int
    sale_item_id: int
    quantity: Decimal
    refund_amount: Decimal
    tax_amount: Decimal


class ReturnOut(ORM):
    id: int
    number: str
    sale_id: int
    reason: str
    refund_total: Decimal
    refund_method: str
    created_at: datetime
    items: list[ReturnItemOut]


class SaleSummary(ORM):
    id: int
    invoice_no: str
    created_at: datetime
    customer_id: int | None
    customer_name: str | None = None
    customer_phone: str | None = None
    cashier_name: str
    item_count: Decimal
    total: Decimal
    status: str
    payment_methods: list[str]


class SaleDetail(SaleSummary):
    subtotal: Decimal
    discount_total: Decimal
    taxable_total: Decimal
    cgst: Decimal
    sgst: Decimal
    round_off: Decimal
    items: list[SaleItemOut]
    payments: list[PaymentOut]
    returns: list[ReturnOut]
    change_due: Decimal = Decimal("0")


class ExchangeOut(ORM):
    sales_return: ReturnOut
    sale: SaleDetail
    credit_used: Decimal
    refund_due: Decimal
