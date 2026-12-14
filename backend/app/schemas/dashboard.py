from decimal import Decimal

from pydantic import BaseModel


class TodayOut(BaseModel):
    sales: Decimal
    bills: int
    items_sold: Decimal


class TrendPoint(BaseModel):
    date: str
    net_sales: Decimal
    bills: int


class TopProduct(BaseModel):
    product_id: int
    name: str
    quantity: Decimal
    revenue: Decimal


class MethodAmount(BaseModel):
    method: str
    amount: Decimal


class PeriodTotals(BaseModel):
    net_sales: Decimal
    bills: int


class DashboardOut(BaseModel):
    today: TodayOut
    stock_value: Decimal
    low_stock_count: int
    active_products: int
    last_30_days: PeriodTotals
    sales_trend: list[TrendPoint]
    top_products: list[TopProduct]
    payment_mix: list[MethodAmount]
