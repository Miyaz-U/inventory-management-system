"""Database initialisation and demo data.

Usage:
    python -m app.seed            # migrate + settings + admin user
    python -m app.seed --demo     # also demo users, catalogue, stock and 30 days of sales
"""

import argparse
import os
import random
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.money import ZERO, cost, money
from app.core.security import hash_password
from app.models import (
    Brand,
    Category,
    Customer,
    Payment,
    Product,
    ProductVariant,
    Purchase,
    PurchaseItem,
    Sale,
    SaleItem,
    StockMovement,
    StoreSettings,
    Supplier,
    User,
)
from app.services.codes import make_ean13, make_sku
from app.services.numbering import next_number
from app.services.queries import IST, as_utc, today_local
from app.services.tax import gst_rate_for, round_to_rupee, split_inclusive

BACKEND_DIR = Path(__file__).resolve().parent.parent


def migrate(database_url: str | None = None) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url or get_settings().database_url)
    command.upgrade(cfg, "head")


def seed_base(db: Session) -> list[str]:
    notes = []
    if db.get(StoreSettings, 1) is None:
        db.add(StoreSettings(id=1, store_name="Trendz Fashion Store", address="12 MG Road, Bengaluru",
                             phone="9800000000"))
    if not db.scalar(select(func.count()).select_from(User)):
        pw = os.environ.get("SEED_ADMIN_PASSWORD", "admin12345")
        db.add(User(username="admin", full_name="Administrator", role="admin", password_hash=hash_password(pw)))
        notes.append("Created user 'admin' (password from SEED_ADMIN_PASSWORD or default 'admin12345' — change it).")
    db.commit()
    return notes


CATALOGUE = [
    # style, name, brand, category, gender, mrp, price, cost, sizes, colours
    ("TSH100", "Classic Crew T-Shirt", "Urban Thread", "T-Shirts", "men", 799, 699, 280, ["S", "M", "L", "XL"], ["Black", "White", "Navy"]),
    ("TSH200", "Oversized Graphic Tee", "Urban Thread", "T-Shirts", "unisex", 999, 899, 340, ["M", "L", "XL"], ["Olive", "Black"]),
    ("SHR100", "Oxford Formal Shirt", "Regal Wear", "Shirts", "men", 1899, 1599, 650, ["S", "M", "L", "XL", "XXL"], ["White", "Sky Blue"]),
    ("JNS100", "Slim Fit Jeans", "Denim Co", "Jeans", "men", 2499, 2199, 900, ["30", "32", "34", "36"], ["Indigo", "Black"]),
    ("KUR100", "Cotton Kurti", "Ethnic Roots", "Kurtis", "women", 1499, 1299, 520, ["XS", "S", "M", "L", "XL"], ["Maroon", "Mustard", "Teal"]),
    ("DRS100", "Floral Midi Dress", "Bloom", "Dresses", "women", 3299, 2999, 1200, ["XS", "S", "M", "L"], ["Pink", "Blue"]),
    ("JKT100", "Bomber Jacket", "Urban Thread", "Jackets", "unisex", 4499, 3999, 1700, ["M", "L", "XL"], ["Black", "Olive"]),
    ("SNK100", "Canvas Sneakers", "StepUp", "Footwear", "unisex", 1999, 1799, 760, ["7", "8", "9", "10"], ["White", "Black"]),
]


def seed_demo(db: Session, days: int = 30, rng_seed: int = 42) -> list[str]:
    if db.scalar(select(func.count()).select_from(Product)):
        return ["Demo catalogue already present — skipped."]
    rng = random.Random(rng_seed)
    admin = db.scalar(select(User).where(User.role == "admin"))
    for uname, name, role in (("manager", "Store Manager", "manager"), ("cashier", "Front Cashier", "cashier")):
        if not db.scalar(select(User).where(User.username == uname)):
            db.add(User(username=uname, full_name=name, role=role, password_hash=hash_password("password123")))
    store = db.get(StoreSettings, 1)
    brands, cats = {}, {}
    supplier = Supplier(name="Sunrise Garments Pvt Ltd", phone="9811111111", email="orders@sunrise.example",
                        gstin="29ABCDE1234F1Z5", address="Tiruppur, TN")
    db.add(supplier)
    start_day = today_local() - timedelta(days=days)
    purchase = Purchase(number=next_number(db, "PUR", start_day), supplier=supplier, supplier_invoice_no="SG-1001",
                        purchase_date=start_day, total=ZERO, user_id=admin.id, notes="Opening stock (demo)")
    db.add(purchase)
    seq = 1
    variants: list[ProductVariant] = []
    opening_ts = as_utc(datetime.combine(start_day, time(9), IST))
    for style, name, brand, cat, gender, mrp, price, unit_cost, sizes, colours in CATALOGUE:
        brands.setdefault(brand, Brand(name=brand))
        cats.setdefault(cat, Category(name=cat))
        p = Product(style_code=style, name=name, brand=brands[brand], category=cats[cat], gender=gender,
                    unit="pair" if cat == "Footwear" else "pcs", mrp=Decimal(mrp), selling_price=Decimal(price),
                    cost_price=Decimal(unit_cost), description=f"{name} by {brand}")
        db.add(p)
        for colour in colours:
            for size in sizes:
                q = Decimal(rng.randint(8, 25))
                v = ProductVariant(product=p, size=size, color=colour, sku=make_sku(style, colour, size),
                                   barcode=make_ean13(seq), avg_cost=cost(unit_cost), stock_qty=q,
                                   reorder_level=Decimal(store.default_reorder_level))
                seq += 1
                db.add(v)
                db.flush()
                purchase.items.append(PurchaseItem(variant_id=v.id, quantity=q, unit_cost=Decimal(unit_cost),
                                                   line_total=money(q * unit_cost)))
                db.add(StockMovement(variant_id=v.id, type="purchase", quantity=q, balance_after=q,
                                     unit_cost=Decimal(unit_cost), reason="Opening stock", ref_type="purchase",
                                     ref_id=purchase.id, user_id=admin.id, created_at=opening_ts))
                variants.append(v)
    purchase.total = money(sum((i.line_total for i in purchase.items), ZERO))
    purchase.created_at = opening_ts
    db.flush()

    cashier = db.scalar(select(User).where(User.username == "cashier"))
    store.upi_id = store.upi_id or "trendzfashion@okaxis"
    customers = [Customer(phone=p, name=n) for p, n in (
        ("9876500001", "Ananya Iyer"), ("9876500002", "Rahul Mehta"), ("9876500003", "Priya Nair"),
        ("9876500004", "Vikram Singh"), ("9876500005", "Fatima Khan"), ("9876500006", "Arjun Reddy"))]
    db.add_all(customers)
    db.flush()
    bills = 0
    for day in range(days - 1, -1, -1):
        d = today_local() - timedelta(days=day)
        for _ in range(rng.randint(3, 9) + (4 if d.weekday() >= 5 else 0)):
            ts = as_utc(datetime.combine(d, time(rng.randint(10, 20), rng.randint(0, 59)), IST))
            if ts > datetime.now(IST):
                continue
            picks = [v for v in rng.sample(variants, rng.randint(1, 3)) if v.stock_qty > v.reorder_level]
            if not picks:
                continue
            sale = Sale(invoice_no=next_number(db, store.invoice_prefix, d), cashier_id=cashier.id,
                        customer_id=customers[bills % 10].id if bills % 10 < len(customers) else None,
                        idempotency_key=f"seed-{bills}", created_at=ts, subtotal=ZERO, discount_total=ZERO,
                        taxable_total=ZERO, cgst=ZERO, sgst=ZERO, round_off=ZERO, total=ZERO)
            db.add(sale)
            db.flush()
            gross = tax_total = taxable_total = ZERO
            for v in picks:
                qty = Decimal(1)
                price = v.price
                rate = gst_rate_for(price, v.product.gst_rate, store)
                taxable, tax = split_inclusive(price * qty, rate)
                sale.items.append(SaleItem(variant_id=v.id, sku=v.sku, name=v.product.name, size=v.size,
                                           color=v.color, quantity=qty, unit_price=price, discount=ZERO,
                                           net_amount=money(price * qty), gst_rate=rate, taxable_value=taxable,
                                           tax_amount=tax, unit_cost=v.avg_cost))
                v.stock_qty -= qty
                db.add(StockMovement(variant_id=v.id, type="sale", quantity=-qty, balance_after=v.stock_qty,
                                     unit_cost=v.avg_cost, ref_type="sale", ref_id=sale.id, user_id=cashier.id,
                                     created_at=ts))
                gross += money(price * qty)
                tax_total += tax
                taxable_total += taxable
            total, round_off = round_to_rupee(gross)
            half = money(tax_total / 2)
            sale.subtotal, sale.taxable_total, sale.cgst, sale.sgst = gross, taxable_total, half, tax_total - half
            sale.round_off, sale.total = round_off, total
            db.add(Payment(sale_id=sale.id, method=rng.choices(["cash", "upi", "card"], [3, 5, 2])[0],
                           amount=total, created_at=ts))
            bills += 1
    db.commit()
    return [f"Demo data: {len(CATALOGUE)} products, {len(variants)} variants, {bills} sales over {days} days.",
            "Demo users: manager / password123, cashier / password123."]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true", help="add demo users, catalogue, stock and sales")
    args = parser.parse_args()
    migrate()
    with SessionLocal() as db:
        notes = seed_base(db)
        if args.demo:
            notes += seed_demo(db)
    print("Database ready.", *notes, sep="\n")


if __name__ == "__main__":
    main()
