"""Deterministic sample-data generator for OrderOps (Phase 7).

Generates realistic Indonesian marketplace orders (1,000 rows) and payments
(920 rows) with deliberately planted data-quality and reconciliation issues:

Orders (`sample_data/sample_orders.csv`, 1,000 rows, seed=42):
- ~25 duplicate order_id rows (R01)
- ~40 total mismatch rows (R02)
- ~15 invalid quantity rows (R03)
- ~12 invalid pricing/discount money rows (R04)
- ~15 invalid/future order_date rows (R05)
- ~20 invalid customer_phone rows including landlines (R06)
- ~25 status conflict rows spread across R07 patterns (R07)
- ~20 missing required cell rows (R08)
- ~12 unknown status/channel rows (R09)
- ~10 suspicious duplicate pairs (R10)

Payments (`sample_data/sample_payments.csv`, 920 rows, seed=42):
- `success` payments matching most `paid` orders
- 30 `paid` orders with no `success` payment record (`paid_no_record`)
- 20 `paid` orders with shifted `payment_amount` (`amount_mismatch`)
- 15 orphan `success` payments with unknown `order_id`s (`orphan_payment`)
- Normal `pending` and `failed` payments (statuses strictly `success`/`pending`/`failed`)
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import random

DEFAULT_SEED = 42
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "sample_data"
TOTAL_BASE_ORDERS = 965
R01_DUPLICATE_COUNT = 25
R10_PAIR_COUNT = 10
TARGET_PAYMENT_ROWS = 920

ORDER_COLUMNS: tuple[str, ...] = (
    "order_id",
    "order_date",
    "customer_name",
    "customer_phone",
    "customer_email",
    "product_name",
    "quantity",
    "unit_price",
    "discount_amount",
    "shipping_cost",
    "total_amount",
    "channel",
    "order_status",
    "payment_status",
)

PAYMENT_COLUMNS: tuple[str, ...] = (
    "payment_id",
    "order_id",
    "payment_date",
    "payment_amount",
    "payment_method",
    "payment_status",
)

_WINDOW_START = date(2026, 9, 1)
_WINDOW_END = date(2026, 11, 30)
_WINDOW_DAYS = (_WINDOW_END - _WINDOW_START).days

_FIRST_NAMES: tuple[str, ...] = (
    "Adi",
    "Agus",
    "Ahmad",
    "Andi",
    "Angga",
    "Arief",
    "Ayu",
    "Bagus",
    "Bambang",
    "Bayu",
    "Budi",
    "Citra",
    "Dedi",
    "Dewi",
    "Dian",
    "Dimas",
    "Eka",
    "Fajar",
    "Fitri",
    "Galih",
    "Gita",
    "Hadi",
    "Hendro",
    "Indah",
    "Intan",
    "Irfan",
    "Joko",
    "Kartika",
    "Lestari",
    "Lina",
    "Maya",
    "Mega",
    "Nadia",
    "Nanda",
    "Nurul",
    "Putri",
    "Rahmat",
    "Rani",
    "Ratna",
    "Reza",
    "Rina",
    "Rizky",
    "Sari",
    "Siti",
    "Sri",
    "Taufik",
    "Tari",
    "Wahyu",
    "Wulan",
    "Yudi",
)

_LAST_NAMES: tuple[str, ...] = (
    "Adiputra",
    "Ananda",
    "Anggraini",
    "Budiman",
    "Cahyono",
    "Firmansyah",
    "Gunawan",
    "Hakim",
    "Halim",
    "Hidayat",
    "Kartono",
    "Kurniawan",
    "Kusuma",
    "Laksana",
    "Lestari",
    "Maharani",
    "Mahendra",
    "Marlina",
    "Nugraha",
    "Nugroho",
    "Permana",
    "Permata",
    "Prasetyo",
    "Pratama",
    "Purba",
    "Puspita",
    "Putra",
    "Rahmawati",
    "Ramadhan",
    "Santoso",
    "Saputra",
    "Setiawan",
    "Siregar",
    "Subekti",
    "Susanto",
    "Utama",
    "Wibowo",
    "Wicaksono",
    "Wijaya",
    "Yulianto",
)

_PRODUCTS: tuple[tuple[str, int], ...] = (
    ("Kopi Arabika Gayo 250g", 86000),
    ("Teh Hijau Matcha Premium", 120000),
    ("Tumbler Stainless 500ml", 96000),
    ("Kemeja Batik Pekalongan", 246000),
    ("Mouse Wireless Ergonomis", 150000),
    ("Tas Ransel Kanvas", 320000),
    ("Keyboard Mechanical 75%", 650000),
    ("Skincare Serum Vitamin C", 116000),
    ("Sepatu Lari Ringan", 480000),
    ("Botol Minum Kaca 1L", 56000),
    ("Lampu Meja LED Belajar", 140000),
    ("Headset Bluetooth ANC", 390000),
    ("Keripik Pisang Lampung 500g", 48000),
    ("Madu Hutan Sumbawa 500ml", 164000),
    ("Jaket Parasut Windbreaker", 278000),
    ("Sarung Tenun Samarinda", 185000),
    ("Blender Mini Portable USB", 175000),
    ("Bantal Leher Memory Foam", 92000),
    ("Charger GaN 65W Fast", 260000),
    ("Powerbank 10000mAh Slim", 210000),
    ("Sambal Roa Manado 200g", 62000),
    ("Rak Buku Kayu Minimalis", 340000),
    ("Mukena Katun Rayon", 196000),
    ("Set Alat Masak Silikon", 158000),
    ("Sandal Kulit Pria", 224000),
)

_MOBILE_PREFIXES: tuple[str, ...] = (
    "0811",
    "0812",
    "0813",
    "0815",
    "0817",
    "0819",
    "0821",
    "0822",
    "0838",
    "0852",
    "0853",
    "0857",
    "0858",
    "0877",
    "0878",
    "0895",
    "0896",
)

_EMAIL_DOMAINS: tuple[str, ...] = (
    "gmail.com",
    "yahoo.co.id",
    "example.id",
    "mail.id",
    "outlook.com",
)

_CHANNELS: tuple[str, ...] = (
    "shopee",
    "tokopedia",
    "tiktok_shop",
    "whatsapp",
    "offline",
)
_CHANNEL_WEIGHTS: tuple[int, ...] = (34, 30, 18, 11, 7)

_SHIPPING_COSTS: tuple[int, ...] = (0, 9000, 12000, 15000, 18000, 22000, 25000, 30000, 35000)

_PAYMENT_METHODS: tuple[str, ...] = (
    "QRIS",
    "BCA Virtual Account",
    "Mandiri Virtual Account",
    "BRI Virtual Account",
    "BNI Virtual Account",
    "GoPay",
    "OVO",
    "ShopeePay",
    "DANA",
    "Bank Transfer",
)

_ID_MONTH_ABBR: dict[int, str] = {
    9: "Sep",
    10: "Okt",
    11: "Nov",
}

_UNPARSEABLE_DATES: tuple[str, ...] = (
    "31/02/2026",
    "2026-13-45",
    "not-a-date",
    "32-11-2026",
    "TBD",
    "99/99/2026",
    "30 Feb 2026",
    "invalid-date",
)

_FUTURE_DATES: tuple[str, ...] = (
    "2027-01-15",
    "2027-02-20",
    "2027-03-10",
    "2027-04-05",
    "2027-05-18",
    "2027-06-22",
    "2027-08-05",
)

_LANDLINE_PHONES: tuple[str, ...] = (
    "0215551234",
    "0224231122",
    "(021) 789-1234",
    "+62218899001",
    "0315678901",
    "0248312345",
    "0614567890",
    "0274512345",
)

_INVALID_MOBILE_PHONES: tuple[str, ...] = (
    "08123",
    "08123456789012345",
    "+14155552671",
    "0812-ABCD-890",
    "1234567890",
    "N/A",
    "081200",
    "+447911123456",
    "008123456789",
    "phone-unknown",
    "081234567",
    "+6581234567",
)

_R07_CONFLICT_PAIRS: tuple[tuple[str, str], ...] = (
    # 5 patterns (25 rows total)
    *(("cancelled", "paid"),) * 5,
    *(("delivered", "unpaid"),) * 5,
    *(("returned", "paid"),) * 5,
    *(("shipped", "failed"),) * 5,
    ("confirmed", "refunded"),
    ("confirmed", "refunded"),
    ("shipped", "refunded"),
    ("shipped", "refunded"),
    ("delivered", "refunded"),
)


def _format_order_date(d: date, rng: random.Random) -> str:
    """Format a valid date with realistic marketplace spreadsheet variations."""
    roll = rng.random()
    if roll < 0.80:
        return d.isoformat()
    if roll < 0.93:
        return d.strftime("%d/%m/%Y")
    if roll < 0.97:
        return f"{d.day:02d} {_ID_MONTH_ABBR[d.month]} {d.year}"
    return d.strftime("%d-%m-%Y")


def _format_mobile_variant(base_08: str, rng: random.Random) -> str:
    """Format a valid Indonesian 08... mobile number with realistic style variations."""
    roll = rng.random()
    if roll < 0.72:
        return base_08
    if roll < 0.85:
        return "+62" + base_08[1:]
    if roll < 0.94:
        return "62" + base_08[1:]
    return f"{base_08[:4]}-{base_08[4:8]}-{base_08[8:]}"


def _alternate_phone_format(raw_phone: str) -> str:
    """Return an equivalent Indonesian mobile format for R10 pair testing."""
    digits = raw_phone.replace(" ", "").replace("-", "")
    if digits.startswith("+62"):
        return "0" + digits[3:]
    if digits.startswith("62"):
        return "+62" + digits[2:]
    return "+62" + digits[1:]


def _alternate_date_format(raw_date: str, iso_date: date) -> str:
    """Return an equivalent date string format for R10 pair testing."""
    if raw_date == iso_date.isoformat():
        return iso_date.strftime("%d/%m/%Y")
    return iso_date.isoformat()


def _parse_iso_or_window_date(raw_date: str, fallback: date) -> date:
    """Parse common generated date strings back to a date inside the window."""
    text = raw_date.strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text)
        except ValueError:
            return fallback
    if len(text) == 10 and text[2] == "/" and text[5] == "/":
        day_s, mon_s, year_s = text.split("/")
        try:
            return date(int(year_s), int(mon_s), int(day_s))
        except ValueError:
            return fallback
    if len(text) == 10 and text[2] == "-" and text[5] == "-":
        day_s, mon_s, year_s = text.split("-")
        try:
            return date(int(year_s), int(mon_s), int(day_s))
        except ValueError:
            return fallback
    parts = text.split()
    if len(parts) == 3:
        inv_month = {abbr: num for num, abbr in _ID_MONTH_ABBR.items()}
        if parts[1] in inv_month:
            try:
                return date(int(parts[2]), inv_month[parts[1]], int(parts[0]))
            except ValueError:
                return fallback
    return fallback


def _next_unique_phone(rng: random.Random, used_phones: set[str]) -> str:
    """Generate a unique valid Indonesian mobile number in 08... format."""
    while True:
        prefix = rng.choice(_MOBILE_PREFIXES)
        suffix = f"{rng.randrange(10_000_000, 100_000_000)}"
        base_08 = f"{prefix}{suffix}"
        if base_08 not in used_phones:
            used_phones.add(base_08)
            return base_08


def _pick_clean_status_pair(rng: random.Random) -> tuple[str, str]:
    """Return a valid (order_status, payment_status) pair weighted toward paid orders."""
    roll = rng.random()
    if roll < 0.56:
        return ("delivered", "paid")
    if roll < 0.74:
        return ("shipped", "paid")
    if roll < 0.87:
        return ("confirmed", "paid")
    if roll < 0.91:
        return ("delivered", "cod_pending")
    if roll < 0.94:
        return ("pending", "unpaid")
    if roll < 0.965:
        return ("cancelled", "unpaid")
    if roll < 0.985:
        return ("cancelled", "failed")
    return ("returned", "refunded")


def _compute_total(qty: Decimal, unit_price: int, discount: int, shipping: int) -> int:
    """Compute exact integer total_amount matching ops.validator.compute_expected_total."""
    total = qty * Decimal(unit_price) - Decimal(discount) + Decimal(shipping)
    return int(total)


def generate_sample_datasets(
    seed: int = DEFAULT_SEED,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Generate deterministic Indonesian sample orders (1,000) and payments (920)."""
    rng = random.Random(seed)
    used_phones: set[str] = set()
    base_orders: list[dict[str, str]] = []
    base_dates: list[date] = []

    for idx in range(TOTAL_BASE_ORDERS):
        order_id = f"ORD-{10001 + idx}"
        order_dt = _WINDOW_START + timedelta(days=rng.randint(0, _WINDOW_DAYS))
        first = rng.choice(_FIRST_NAMES)
        last = rng.choice(_LAST_NAMES)
        customer_name = f"{first} {last}"
        phone_08 = _next_unique_phone(rng, used_phones)
        customer_phone = _format_mobile_variant(phone_08, rng)

        if rng.random() < 0.85:
            domain = rng.choice(_EMAIL_DOMAINS)
            customer_email = f"{first.lower()}.{last.lower()}{idx + 1}@{domain}"
        else:
            customer_email = ""

        product_name, unit_price = rng.choice(_PRODUCTS)
        quantity = rng.choices([1, 2, 3, 4], weights=[55, 28, 12, 5], k=1)[0]
        subtotal = quantity * unit_price
        discount_pct = rng.choice([0, 0, 0, 5, 10, 15])
        discount_amount = ((subtotal * discount_pct) // 100_000) * 1000
        shipping_cost = rng.choice(_SHIPPING_COSTS)
        total_amount = subtotal - discount_amount + shipping_cost

        channel = rng.choices(_CHANNELS, weights=_CHANNEL_WEIGHTS, k=1)[0]
        order_status, payment_status = _pick_clean_status_pair(rng)

        base_orders.append(
            {
                "order_id": order_id,
                "order_date": _format_order_date(order_dt, rng),
                "customer_name": customer_name,
                "customer_phone": customer_phone,
                "customer_email": customer_email,
                "product_name": product_name,
                "quantity": str(quantity),
                "unit_price": str(unit_price),
                "discount_amount": str(discount_amount),
                "shipping_cost": str(shipping_cost),
                "total_amount": str(total_amount),
                "channel": channel,
                "order_status": order_status,
                "payment_status": payment_status,
            }
        )
        base_dates.append(order_dt)

    # Indices 0..24: reserved clean rows for R01 duplicates.
    r01_duplicates = [dict(base_orders[i]) for i in range(R01_DUPLICATE_COUNT)]

    # Indices 25..34: reserved clean rows for R10 suspicious duplicates (different order_id).
    r10_clones: list[dict[str, str]] = []
    for offset in range(R10_PAIR_COUNT):
        src_idx = R01_DUPLICATE_COUNT + offset
        clone = dict(base_orders[src_idx])
        clone["order_id"] = f"ORD-{10001 + TOTAL_BASE_ORDERS + offset}"
        if offset % 2 == 0:
            clone["customer_phone"] = _alternate_phone_format(clone["customer_phone"])
        if offset % 2 == 1:
            clone["order_date"] = _alternate_date_format(
                clone["order_date"],
                base_dates[src_idx],
            )
        r10_clones.append(clone)

    cursor = R01_DUPLICATE_COUNT + R10_PAIR_COUNT

    # R02: 40 total mismatches (abs(total_amount - expected_total) > 1).
    for i in range(cursor, cursor + 40):
        row = base_orders[i]
        expected = int(row["total_amount"])
        delta = rng.choice([-25000, -15000, -10000, -5000, 5000, 10000, 18000, 35000])
        shifted = expected + delta
        if shifted < 10000 or shifted == expected:
            shifted = expected + 15000
        row["total_amount"] = str(shifted)
    cursor += 40

    # R03: 15 invalid quantities without triggering R02/R04.
    for offset, i in enumerate(range(cursor, cursor + 15)):
        row = base_orders[i]
        unit_price = int(row["unit_price"])
        shipping = int(row["shipping_cost"])
        if offset < 5:
            row["quantity"] = "0"
            row["discount_amount"] = "0"
            row["total_amount"] = str(shipping)
            row["order_status"] = "pending"
            row["payment_status"] = "unpaid"
        elif offset < 9:
            qty_str = "1.5" if offset % 2 == 0 else "2.5"
            row["quantity"] = qty_str
            discount = int(row["discount_amount"])
            row["total_amount"] = str(
                _compute_total(Decimal(qty_str), unit_price, discount, shipping)
            )
        elif offset < 12:
            qty_str = "-1" if offset == 9 else "-2"
            row["quantity"] = qty_str
            row["discount_amount"] = "0"
            row["total_amount"] = str(
                _compute_total(Decimal(qty_str), unit_price, 0, shipping)
            )
            row["order_status"] = "cancelled"
            row["payment_status"] = "unpaid"
        else:
            row["quantity"] = ("dua", "satu", "pcs")[offset - 12]
            row["order_status"] = "pending"
            row["payment_status"] = "unpaid"
    cursor += 15

    # R04: 12 invalid money values without triggering R02/R03/R07.
    for offset, i in enumerate(range(cursor, cursor + 12)):
        row = base_orders[i]
        qty = Decimal(row["quantity"])
        unit_price = int(row["unit_price"])
        discount = int(row["discount_amount"])
        shipping = int(row["shipping_cost"])
        row["order_status"] = "pending"
        row["payment_status"] = "unpaid"
        if offset < 3:
            unit_price = -unit_price
            discount = 0
            row["unit_price"] = str(unit_price)
            row["discount_amount"] = "0"
        elif offset < 6:
            shipping = -15000
            row["shipping_cost"] = str(shipping)
        elif offset < 9:
            discount = -10000
            row["discount_amount"] = str(discount)
        else:
            discount = int(qty * unit_price) + 20000
            row["discount_amount"] = str(discount)
        row["total_amount"] = str(_compute_total(qty, unit_price, discount, shipping))
    cursor += 12

    # R05: 15 invalid/future dates.
    for offset, i in enumerate(range(cursor, cursor + 15)):
        row = base_orders[i]
        if offset < 8:
            row["order_date"] = _UNPARSEABLE_DATES[offset]
        else:
            row["order_date"] = _FUTURE_DATES[offset - 8]
    cursor += 15

    # R06: 20 invalid phones (8 landlines + 12 invalid mobile formats).
    for offset, i in enumerate(range(cursor, cursor + 20)):
        row = base_orders[i]
        if offset < len(_LANDLINE_PHONES):
            row["customer_phone"] = _LANDLINE_PHONES[offset]
        else:
            row["customer_phone"] = _INVALID_MOBILE_PHONES[offset - len(_LANDLINE_PHONES)]
    cursor += 20

    # R07: 25 status conflicts spread evenly across the R07 patterns.
    for offset, i in enumerate(range(cursor, cursor + 25)):
        order_status, payment_status = _R07_CONFLICT_PAIRS[offset]
        base_orders[i]["order_status"] = order_status
        base_orders[i]["payment_status"] = payment_status
    cursor += 25

    # R08: 20 missing required values across non-quantity required columns.
    missing_columns_plan: tuple[str, ...] = (
        "customer_name",
        "customer_name",
        "customer_name",
        "customer_phone",
        "customer_phone",
        "customer_phone",
        "product_name",
        "product_name",
        "product_name",
        "order_date",
        "order_date",
        "order_date",
        "channel",
        "channel",
        "order_status",
        "order_status",
        "order_id",
        "order_id",
        "total_amount",
        "total_amount",
    )
    for offset, i in enumerate(range(cursor, cursor + 20)):
        col = missing_columns_plan[offset]
        row = base_orders[i]
        row[col] = ""
        if col == "order_status":
            row["payment_status"] = "unpaid"
        elif col == "total_amount":
            row["order_status"] = "pending"
            row["payment_status"] = "unpaid"
    cursor += 20

    # R09: 12 unknown status/channel values (avoiding R07/paid interactions).
    unknown_enums_plan: tuple[tuple[str, str], ...] = (
        ("channel", "lazada"),
        ("channel", "blibli"),
        ("channel", "bukalapak"),
        ("channel", "instagram"),
        ("order_status", "completed"),
        ("order_status", "processing"),
        ("order_status", "in_transit"),
        ("order_status", "canceled"),
        ("payment_status", "settled"),
        ("payment_status", "chargeback"),
        ("payment_status", "pending_verification"),
        ("payment_status", "void"),
    )
    for offset, i in enumerate(range(cursor, cursor + 12)):
        col, bad_val = unknown_enums_plan[offset]
        row = base_orders[i]
        row[col] = bad_val
        if col == "order_status":
            row["payment_status"] = "unpaid"
        elif col == "payment_status":
            row["order_status"] = "pending"
    cursor += 12

    # Track which base order_ids are R02-mutated so payment amount_mismatch is cleanly isolated.
    r02_order_ids = {base_orders[i]["order_id"] for i in range(35, 75)}

    all_orders = base_orders + r01_duplicates + r10_clones
    rng.shuffle(all_orders)

    payments = _build_payments(all_orders, r02_order_ids, rng)
    return all_orders, payments


def _build_payments(
    orders: list[dict[str, str]],
    r02_order_ids: set[str],
    rng: random.Random,
) -> list[dict[str, str]]:
    """Build ~920 deterministic payment records aligned with ops.reconcile SQL semantics."""
    deduped_orders: list[dict[str, str]] = []
    seen_order_ids: set[str] = set()
    for row in orders:
        oid = row["order_id"].strip()
        if not oid or oid in seen_order_ids:
            continue
        seen_order_ids.add(oid)
        deduped_orders.append(row)

    paid_orders: list[dict[str, str]] = []
    pending_candidates: list[dict[str, str]] = []
    failed_candidates: list[dict[str, str]] = []

    for row in deduped_orders:
        pstatus = row["payment_status"].strip().lower()
        try:
            amount_val = int(Decimal(row["total_amount"]))
        except Exception:
            amount_val = 0

        if amount_val <= 0:
            continue

        if pstatus == "paid":
            paid_orders.append(row)
        elif pstatus in {"unpaid", "cod_pending"}:
            pending_candidates.append(row)
        elif pstatus == "failed":
            failed_candidates.append(row)

    # Prefer non-R02 paid orders for the 30 paid_no_record and 20 amount_mismatch buckets.
    clean_paid_pool = [r for r in paid_orders if r["order_id"] not in r02_order_ids]
    rng.shuffle(clean_paid_pool)

    no_record_ids = {r["order_id"] for r in clean_paid_pool[:30]}
    mismatch_ids = {r["order_id"] for r in clean_paid_pool[30:50]}

    payment_rows: list[dict[str, str]] = []
    matched_paid_orders: list[dict[str, str]] = []

    for row in paid_orders:
        oid = row["order_id"]
        if oid in no_record_ids:
            continue

        order_total = int(Decimal(row["total_amount"]))
        order_dt = _parse_iso_or_window_date(row["order_date"], _WINDOW_END)
        pay_dt = min(_WINDOW_END, order_dt + timedelta(days=rng.choice([0, 0, 1])))
        method = rng.choice(_PAYMENT_METHODS)

        if oid in mismatch_ids:
            shift = rng.choice([-25000, -15000, -10000, -5000, 5000, 10000, 15000, 25000])
            pay_amount = order_total + shift
            if pay_amount < 1000 or abs(pay_amount - order_total) <= 1:
                pay_amount = order_total + 10000
        else:
            pay_amount = order_total
            matched_paid_orders.append(row)

        payment_rows.append(
            {
                "payment_id": "",
                "order_id": oid,
                "payment_date": pay_dt.isoformat(),
                "payment_amount": str(pay_amount),
                "payment_method": method,
                "payment_status": "success",
            }
        )

    # 15 orphan success payments with unknown order_ids.
    for idx in range(15):
        pay_dt = _WINDOW_START + timedelta(days=rng.randint(0, _WINDOW_DAYS))
        pay_amount = rng.choice([85000, 120000, 145000, 199000, 235000, 280000, 340000])
        payment_rows.append(
            {
                "payment_id": "",
                "order_id": f"ORD-99{idx + 1:03d}",
                "payment_date": pay_dt.isoformat(),
                "payment_amount": str(pay_amount),
                "payment_method": rng.choice(_PAYMENT_METHODS),
                "payment_status": "success",
            }
        )

    # Fill the remaining slots up to TARGET_PAYMENT_ROWS (920) with normal pending & failed rows.
    remaining_slots = max(0, TARGET_PAYMENT_ROWS - len(payment_rows))
    rng.shuffle(pending_candidates)
    rng.shuffle(failed_candidates)
    rng.shuffle(matched_paid_orders)

    non_success_rows: list[dict[str, str]] = []

    for row in pending_candidates:
        order_dt = _parse_iso_or_window_date(row["order_date"], _WINDOW_END)
        pay_dt = min(_WINDOW_END, order_dt + timedelta(days=rng.choice([0, 1])))
        non_success_rows.append(
            {
                "payment_id": "",
                "order_id": row["order_id"],
                "payment_date": pay_dt.isoformat(),
                "payment_amount": str(int(Decimal(row["total_amount"]))),
                "payment_method": rng.choice(_PAYMENT_METHODS),
                "payment_status": "pending",
            }
        )

    for row in failed_candidates:
        order_dt = _parse_iso_or_window_date(row["order_date"], _WINDOW_END)
        pay_dt = min(_WINDOW_END, order_dt)
        non_success_rows.append(
            {
                "payment_id": "",
                "order_id": row["order_id"],
                "payment_date": pay_dt.isoformat(),
                "payment_amount": str(int(Decimal(row["total_amount"]))),
                "payment_method": rng.choice(_PAYMENT_METHODS),
                "payment_status": "failed",
            }
        )

    retry_idx = 0
    while len(non_success_rows) < remaining_slots and retry_idx < len(matched_paid_orders):
        row = matched_paid_orders[retry_idx]
        retry_idx += 1
        order_dt = _parse_iso_or_window_date(row["order_date"], _WINDOW_END)
        non_success_rows.append(
            {
                "payment_id": "",
                "order_id": row["order_id"],
                "payment_date": order_dt.isoformat(),
                "payment_amount": str(int(Decimal(row["total_amount"]))),
                "payment_method": rng.choice(_PAYMENT_METHODS),
                "payment_status": "failed",
            }
        )

    payment_rows.extend(non_success_rows[:remaining_slots])
    rng.shuffle(payment_rows)

    for idx, row in enumerate(payment_rows, start=1):
        row["payment_id"] = f"PAY-{50000 + idx}"

    return payment_rows


def write_sample_data(
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    seed: int = DEFAULT_SEED,
) -> tuple[Path, Path]:
    """Generate and write sample_orders.csv and sample_payments.csv deterministically."""
    output_dir.mkdir(parents=True, exist_ok=True)
    orders, payments = generate_sample_datasets(seed=seed)

    orders_path = output_dir / "sample_orders.csv"
    payments_path = output_dir / "sample_payments.csv"

    with orders_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(ORDER_COLUMNS), lineterminator="\n")
        writer.writeheader()
        writer.writerows(orders)

    with payments_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(PAYMENT_COLUMNS), lineterminator="\n")
        writer.writeheader()
        writer.writerows(payments)

    return orders_path, payments_path


def main() -> None:
    """CLI entrypoint for regenerating deterministic sample datasets."""
    parser = argparse.ArgumentParser(
        description="Generate deterministic Indonesian marketplace sample orders and payments CSVs."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where sample_orders.csv and sample_payments.csv are written.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Random seed for deterministic generation (default: 42).",
    )
    args = parser.parse_args()

    orders_path, payments_path = write_sample_data(
        output_dir=args.output_dir,
        seed=args.seed,
    )
    print(f"Wrote {orders_path} and {payments_path} (seed={args.seed}).")


if __name__ == "__main__":
    main()
