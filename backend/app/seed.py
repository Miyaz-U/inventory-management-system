"""Database initialisation and demo data.

Usage:
    python -m app.seed                               # migrate + settings + admin user
    python -m app.seed --demo                        # also demo users, catalogue, stock and 30 days of sales
    python -m app.seed --demo --extended-history     # same, with 400 days of sales (seasonal + festival scenarios)

All demo data is SIMULATED and marked as such (store_settings.demo_data_info); the app labels it everywhere.
Demo data is only ever added to an empty store: if real sales or a real catalogue exist, seeding is refused
before anything is changed.
"""

import argparse
import os
import random
import sys
from datetime import UTC, date, datetime, time, timedelta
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
    FestivalEvent,
    InventoryBalance,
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
    utcnow,
)
from app.services import stores
from app.services.codes import make_ean13, make_sku
from app.services.demo_data import DEMO_LABEL, demo_info, real_sales_count
from app.services.numbering import next_number
from app.services.queries import IST, today_local
from app.services.tax import gst_rate_for, round_to_rupee, split_inclusive

BACKEND_DIR = Path(__file__).resolve().parent.parent


def migrate(database_url: str | None = None) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url or get_settings().database_url)
    command.upgrade(cfg, "head")


def seed_base(db: Session) -> list[str]:
    notes = []
    fresh = db.get(StoreSettings, 1) is None
    if fresh:
        db.add(StoreSettings(id=1, store_name="Trendz Fashion Store", address="12 MG Road, Bengaluru",
                             phone="9800000000"))
    if not db.scalar(select(func.count()).select_from(User)):
        pw = os.environ.get("SEED_ADMIN_PASSWORD", "admin12345")
        db.add(User(username="admin", full_name="Administrator", role="admin", password_hash=hash_password(pw)))
        notes.append("Created user 'admin' (password from SEED_ADMIN_PASSWORD or default 'admin12345' — change it).")
    db.flush()
    main = stores.ensure_default_store(db)
    if fresh:  # a new database: the migration created the first store before these details existed
        main.name, main.address, main.phone = "Trendz Fashion Store", "12 MG Road, Bengaluru", "9800000000"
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


EXTENDED_DAYS = 400


def _ist(dt: datetime) -> datetime:
    """A local (IST) wall-clock time as UTC, the way the app stores timestamps."""
    return dt.astimezone(UTC)


class DemoSeedRefused(Exception):
    """Demo seeding would mix simulated data into real data. Raised before any change is made."""


def check_demo_allowed(db: Session, extended: bool = False) -> str | None:
    """Validate before writing anything. Returns a note when demo data is already present (nothing to do);
    raises DemoSeedRefused when seeding would touch real business data."""
    real = real_sales_count(db)
    if real:
        raise DemoSeedRefused(f"Refused: {real} real sale(s) exist. Demo data is never added to a store with real "
                              "sales. Nothing was changed.")
    info = demo_info(db)
    if info is not None:
        if extended and info.get("kind") != "extended":
            raise DemoSeedRefused(f"Refused: {info.get('days')}-day demo data is already present. The extended "
                                  "history needs a fresh database. Nothing was changed.")
        return f"Demo data already present ({info.get('days')} days, simulated) — skipped."
    if db.scalar(select(func.count()).select_from(Product)):
        raise DemoSeedRefused("Refused: a product catalogue already exists without the demo marker, so it is "
                              "treated as real business data. Demo data is only added to an empty store. "
                              "Nothing was changed.")
    return None


# Extended demo only: seasonal demand by category (month -> multiplier; default 1.0) and fictional festivals.
SEASON = {
    "Jackets": {11: 1.8, 12: 2.0, 1: 1.8, 2: 1.2, 4: 0.5, 5: 0.4, 6: 0.4, 7: 0.5},
    "Dresses": {3: 1.3, 4: 1.5, 5: 1.5, 6: 1.2, 11: 0.8, 12: 0.7},
    "Kurtis": {8: 1.3, 9: 1.4, 10: 1.6},
}
# (name, type, days from today to the start, length, categories (None = all), expected change %, prep days)
DEMO_FESTIVALS = [
    ("Demo Lights Festival (simulated)", "festival", -345, 5, ["Kurtis", "Dresses"], 60, 21),
    ("Demo Lights Festival (simulated)", "festival", 20, 5, ["Kurtis", "Dresses"], 60, 21),
    ("Demo Monsoon Sale (simulated)", "promotion", -170, 4, None, 30, 7),
]
DEMO_NOTE = "Fictional entry created by the simulated demo seed: not a real festival date and not business evidence."


def _season(cat: str, d: date) -> float:
    return SEASON.get(cat, {}).get(d.month, 1.0)


def seed_demo(db: Session, days: int | None = None, rng_seed: int = 42, extended: bool = False) -> list[str]:
    """Create SIMULATED demo data in an empty store (30 days, or 400 with `extended=True`)."""
    skip = check_demo_allowed(db, extended)
    if skip:
        return [skip]
    days = days or (EXTENDED_DAYS if extended else 30)
    rng = random.Random(rng_seed)
    admin = db.scalar(select(User).where(User.role == "admin"))
    for uname, name, role in (("manager", "Store Manager", "manager"), ("cashier", "Front Cashier", "cashier")):
        if not db.scalar(select(User).where(User.username == uname)):
            db.add(User(username=uname, full_name=name, role=role, password_hash=hash_password("password123")))
    db.flush()
    main_store = stores.ensure_default_store(db)
    loc = stores.resolve_location(db, admin, main_store, None, "receive")
    for u in db.scalars(select(User).where(User.username.in_(("manager", "cashier")))):
        stores.grant_access(db, u, main_store)
    store = db.get(StoreSettings, 1)
    brands, cats = {}, {}
    supplier = Supplier(name="Sunrise Garments Pvt Ltd", phone="9811111111", email="orders@sunrise.example",
                        gstin="29ABCDE1234F1Z5", address="Tiruppur, TN")
    db.add(supplier)
    start_day = today_local() - timedelta(days=days)
    purchase = Purchase(number=next_number(db, "PUR", start_day), supplier=supplier, supplier_invoice_no="SG-1001",
                        purchase_date=start_day, total=ZERO, user_id=admin.id, notes="Opening stock (demo)",
                        location_id=loc.id)
    db.add(purchase)
    seq = 1
    variants: list[ProductVariant] = []
    opening_ts = _ist(datetime.combine(start_day, time(9), IST))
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
                db.add(StockMovement(variant_id=v.id, location_id=loc.id, type="purchase", quantity=q, balance_after=q,
                                     unit_cost=Decimal(unit_cost), reason="Opening stock", ref_type="purchase",
                                     ref_id=purchase.id, user_id=admin.id, created_at=opening_ts))
                variants.append(v)
    purchase.total = money(sum((i.line_total for i in purchase.items), ZERO))
    purchase.created_at = opening_ts
    db.flush()

    cashier = db.scalar(select(User).where(User.username == "cashier"))
    store.upi_id = store.upi_id or "trendzfashion@okaxis"
    main_store.upi_id = main_store.upi_id or store.upi_id
    customers = [Customer(phone=p, name=n) for p, n in (
        ("9876500001", "Ananya Iyer"), ("9876500002", "Rahul Mehta"), ("9876500003", "Priya Nair"),
        ("9876500004", "Vikram Singh"), ("9876500005", "Fatima Khan"), ("9876500006", "Arjun Reddy"))]
    db.add_all(customers)
    db.flush()
    bills = 0
    festival_days: dict[date, set[str] | None] = {}
    if extended:
        festival_days = _add_demo_festivals(db, cats, opening_ts, admin.id)
    restock_no = 0
    for day in range(days - 1, -1, -1):
        d = today_local() - timedelta(days=day)
        if extended and day % 7 == 0:
            restock_no += _restock(db, variants, supplier, d, admin.id, loc.id)
        n = rng.randint(3, 9) + (4 if d.weekday() >= 5 else 0)
        if extended and d in festival_days:
            n = round(n * 1.8)
        for _ in range(n):
            ts = _ist(datetime.combine(d, time(rng.randint(10, 20), rng.randint(0, 59)), IST))
            if ts > datetime.now(IST):
                continue
            if extended:
                fest = festival_days.get(d, False)
                weights = [_season(v.product.category.name, d)
                           * (1.8 if fest is None or (fest and v.product.category.name in fest) else 1.0)
                           for v in variants]
                chosen = {v.id: v for v in rng.choices(variants, weights, k=rng.randint(1, 3))}
                picks = [v for v in chosen.values() if v.stock_qty > 0]
            else:
                picks = [v for v in rng.sample(variants, rng.randint(1, 3)) if v.stock_qty > v.reorder_level]
            if not picks:
                continue
            sale = Sale(invoice_no=next_number(db, main_store.invoice_prefix, d), cashier_id=cashier.id,
                        location_id=loc.id,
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
                db.add(StockMovement(variant_id=v.id, location_id=loc.id, type="sale", quantity=-qty,
                                     balance_after=v.stock_qty,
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
    # One location in the demo store, so each variant's location balance equals its total.
    db.add_all(InventoryBalance(variant_id=v.id, location_id=loc.id, quantity=v.stock_qty) for v in variants)
    store.demo_data_info = {
        "simulated": True, "label": DEMO_LABEL, "kind": "extended" if extended else "default", "days": days,
        "seeded_at": utcnow().isoformat(), "rng_seed": rng_seed, "sales": bills,
        "note": "All sales, purchases, customers and calendar entries created by the demo seed are simulated. "
                "Sales recorded after seeded_at are real business data (the data is then labelled mixed).",
    }
    db.commit()
    notes = [f"SIMULATED demo data: {len(CATALOGUE)} products, {len(variants)} variants, {bills} sales over "
             f"{days} days (labelled \"{DEMO_LABEL}\" in the app).",
             "Demo users: manager / password123, cashier / password123."]
    if extended:
        notes.append(f"Extended history: seasonal demand, {restock_no} restock purchases and "
                     f"{len(DEMO_FESTIVALS)} fictional calendar entries marked simulated.")
    return notes


def _add_demo_festivals(db: Session, cats: dict, recorded_at: datetime, user_id: int) -> dict:
    """Fictional calendar entries (is_simulated=True), recorded at the start of the demo history so simulated
    backtests can see them. Returns {day: affected category names, or None for all categories}."""
    days: dict = {}
    for name, kind, offset, length, cat_names, pct, prep in DEMO_FESTIVALS:
        start = today_local() + timedelta(days=offset)
        f = FestivalEvent(name=name, type=kind, start_date=start, end_date=start + timedelta(days=length - 1),
                          states=[], category_ids=sorted(cats[c].id for c in cat_names) if cat_names else [],
                          expected_change_pct=Decimal(pct), prep_days=prep, notes=DEMO_NOTE, is_active=True,
                          is_simulated=True, recorded_at=recorded_at, recorded_by=user_id)
        db.add(f)
        db.flush()
        f.lineage_id = f.id
        for i in range(length):
            days[start + timedelta(days=i)] = set(cat_names) if cat_names else None
    return days


def _restock(db: Session, variants: list[ProductVariant], supplier: Supplier, d: date, user_id: int,
             location_id: int) -> int:
    """Extended demo only: a weekly simulated purchase bringing low variants back to 25 units."""
    low = [v for v in variants if v.stock_qty <= v.reorder_level + 2]
    if not low:
        return 0
    ts = _ist(datetime.combine(d, time(9), IST))
    p = Purchase(number=next_number(db, "PUR", d), supplier=supplier, supplier_invoice_no=f"SG-R{d:%y%m%d}",
                 purchase_date=d, total=ZERO, user_id=user_id, notes="Restock (simulated demo)", created_at=ts,
                 location_id=location_id)
    db.add(p)
    db.flush()
    for v in low:
        q = Decimal(25) - v.stock_qty
        unit_cost = v.product.cost_price
        p.items.append(PurchaseItem(variant_id=v.id, quantity=q, unit_cost=unit_cost, line_total=money(q * unit_cost)))
        v.stock_qty += q
        db.add(StockMovement(variant_id=v.id, location_id=location_id, type="purchase", quantity=q,
                             balance_after=v.stock_qty, unit_cost=unit_cost, reason="Restock (simulated demo)", ref_type="purchase", ref_id=p.id,
                             user_id=user_id, created_at=ts))
    p.total = money(sum((i.line_total for i in p.items), ZERO))
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true", help="add SIMULATED demo users, catalogue, stock and sales")
    parser.add_argument("--extended-history", action="store_true",
                        help=f"with --demo: {EXTENDED_DAYS} days of simulated sales instead of 30 (empty store only)")
    args = parser.parse_args()
    if args.extended_history and not args.demo:
        parser.error("--extended-history requires --demo")
    migrate()
    with SessionLocal() as db:
        if args.demo:
            try:  # validate before any change, including the base settings and admin user
                check_demo_allowed(db, args.extended_history)
            except DemoSeedRefused as e:
                print(e, file=sys.stderr)
                sys.exit(2)
        notes = seed_base(db)
        if args.demo:
            notes += seed_demo(db, extended=args.extended_history)
    print("Database ready.", *notes, sep="\n")


if __name__ == "__main__":
    main()
