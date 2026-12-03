"""Order business-logic validation module (Phase 2 & Phase 3 — Rules R01–R10).

Validates loaded orders without deleting or silently modifying any raw row or
cell value. Every violation is flagged as an :class:`IssueRecord` referencing
the original spreadsheet row number (header = row 1, first data row = row 2).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Iterator, Mapping, Sequence

import pandas as pd

from ops.loader import REQUIRED_ORDER_COLUMNS

TOTAL_TOLERANCE = Decimal("1")

SEVERITY_LEVELS: tuple[str, ...] = ("High", "Medium", "Low")
VALIDATION_STATUSES: tuple[str, ...] = ("valid", "flagged")

ALLOWED_ORDER_STATUSES: tuple[str, ...] = (
    "pending",
    "confirmed",
    "shipped",
    "delivered",
    "cancelled",
    "returned",
)
ALLOWED_PAYMENT_STATUSES: tuple[str, ...] = (
    "unpaid",
    "paid",
    "failed",
    "refunded",
    "cod_pending",
)
ALLOWED_CHANNELS: tuple[str, ...] = (
    "shopee",
    "tokopedia",
    "tiktok_shop",
    "whatsapp",
    "offline",
)

ISSUE_REPORT_COLUMNS: tuple[str, ...] = (
    "row_number",
    "order_id",
    "rule_code",
    "severity",
    "column",
    "original_value",
    "expected_value",
    "message",
)

_TOTAL_FORMULA_COLUMNS: tuple[str, ...] = (
    "quantity",
    "unit_price",
    "discount_amount",
    "shipping_cost",
    "total_amount",
)
_EXPECTED_TOTAL_INPUT_COLUMNS: tuple[str, ...] = (
    "quantity",
    "unit_price",
    "discount_amount",
    "shipping_cost",
)

_R07_STATUS_CONFLICTS: dict[tuple[str, str], str] = {
    ("cancelled", "paid"): "Cancelled order cannot have payment_status 'paid'.",
    ("delivered", "unpaid"): "Delivered order cannot have payment_status 'unpaid'.",
    ("returned", "paid"): "Returned order cannot remain in payment_status 'paid'.",
    ("shipped", "failed"): "Shipped order cannot have payment_status 'failed'.",
    ("confirmed", "refunded"): "Confirmed order conflicts with payment_status 'refunded'.",
    ("shipped", "refunded"): "Shipped order conflicts with payment_status 'refunded'.",
    ("delivered", "refunded"): "Delivered order conflicts with payment_status 'refunded'.",
}

_INDONESIAN_MONTH_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bjanuari\b", re.IGNORECASE), "Jan"),
    (re.compile(r"\bfebruari\b", re.IGNORECASE), "Feb"),
    (re.compile(r"\bpebruari\b", re.IGNORECASE), "Feb"),
    (re.compile(r"\bpeb\b", re.IGNORECASE), "Feb"),
    (re.compile(r"\bmaret\b", re.IGNORECASE), "Mar"),
    (re.compile(r"\bmei\b", re.IGNORECASE), "May"),
    (re.compile(r"\bjuni\b", re.IGNORECASE), "Jun"),
    (re.compile(r"\bjuli\b", re.IGNORECASE), "Jul"),
    (re.compile(r"\bagustus\b", re.IGNORECASE), "Aug"),
    (re.compile(r"\bagu\b", re.IGNORECASE), "Aug"),
    (re.compile(r"\boktober\b", re.IGNORECASE), "Oct"),
    (re.compile(r"\bokt\b", re.IGNORECASE), "Oct"),
    (re.compile(r"\bnopember\b", re.IGNORECASE), "Nov"),
    (re.compile(r"\bnop\b", re.IGNORECASE), "Nov"),
    (re.compile(r"\bdesember\b", re.IGNORECASE), "Dec"),
    (re.compile(r"\bdes\b", re.IGNORECASE), "Dec"),
)

_DATE_STRPTIME_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M:%S",
    "%d-%m-%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y %H:%M",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
)

_EXCEL_EPOCH = date(1899, 12, 30)
_EXCEL_SERIAL_MIN = Decimal("20000")
_EXCEL_SERIAL_MAX = Decimal("80000")

_ID_MOBILE_RE = re.compile(r"(?:08|\+628|628)\d{8,12}")
_ID_LANDLINE_RE = re.compile(r"(?:0[1-79]\d{6,}|(?:\+?62)[1-79]\d{6,})")
_EMAIL_LOCAL_RE = re.compile(r"[A-Za-z0-9._%+-]+")
_EMAIL_LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")


@dataclass(frozen=True)
class RuleInfo:
    """Metadata describing a validation rule."""

    code: str
    label: str
    severity: str
    description: str


IMPLEMENTED_RULES: tuple[RuleInfo, ...] = (
    RuleInfo(
        code="R01",
        label="Duplicate order_id",
        severity="High",
        description="Flag every duplicate order_id after the first occurrence.",
    ),
    RuleInfo(
        code="R02",
        label="Total mismatch",
        severity="High",
        description="Flag rows where abs(total_amount - expected_total) > 1.",
    ),
    RuleInfo(
        code="R03",
        label="Invalid quantity",
        severity="High",
        description="Flag rows where quantity is missing, not a whole number, or <= 0.",
    ),
    RuleInfo(
        code="R04",
        label="Invalid pricing/discount",
        severity="Medium",
        description="Flag negative unit_price, shipping_cost, or discount_amount, or discount > quantity * unit_price.",
    ),
    RuleInfo(
        code="R05",
        label="Invalid/future order_date",
        severity="Medium",
        description="Flag unparseable order_date values or dates in the future.",
    ),
    RuleInfo(
        code="R06",
        label="Invalid phone/email",
        severity="Medium",
        description="Flag non-Indonesian mobile phones (including landlines) and malformed emails.",
    ),
    RuleInfo(
        code="R07",
        label="Status conflict",
        severity="High",
        description="Flag contradictory order_status and payment_status pairs.",
    ),
    RuleInfo(
        code="R08",
        label="Empty required cell",
        severity="High",
        description="Flag empty cells in any required order column.",
    ),
    RuleInfo(
        code="R09",
        label="Invalid or non-lowercase enum",
        severity="Medium",
        description="Flag unknown or non-lowercase order_status, payment_status, or channel values.",
    ),
    RuleInfo(
        code="R10",
        label="Suspicious duplicate order",
        severity="Low",
        description="Flag rows matching customer_phone + product_name + total_amount + order_date under different order_ids.",
    ),
)


@dataclass(frozen=True)
class IssueRecord:
    """Single business-logic validation issue flagged on an order row."""

    row_number: int
    order_id: str
    rule_code: str
    severity: str
    column: str
    original_value: str
    expected_value: str
    message: str

    def to_dict(self) -> dict[str, int | str]:
        """Convert this issue record to a flat dictionary matching ISSUE_REPORT_COLUMNS."""
        return {
            "row_number": self.row_number,
            "order_id": self.order_id,
            "rule_code": self.rule_code,
            "severity": self.severity,
            "column": self.column,
            "original_value": self.original_value,
            "expected_value": self.expected_value,
            "message": self.message,
        }


@dataclass(frozen=True)
class ValidationSummary:
    """Aggregated counts and Indonesian Rupiah totals for the Validation Dashboard."""

    total_orders: int
    total_order_value: Decimal
    clean_orders: int
    flagged_orders: int
    flagged_pct: float
    total_issues: int
    rule_counts: dict[str, int]
    severity_counts: dict[str, int]
    unparseable_total_amount_count: int


@dataclass(frozen=True)
class ValidationResult:
    """Complete output of running order validation."""

    validated_orders: pd.DataFrame
    issues: tuple[IssueRecord, ...]
    issues_report: pd.DataFrame
    summary: ValidationSummary


def _is_empty(value: object) -> bool:
    """Return True if value is None, NaN/NA, or blank after trimming whitespace."""
    if value is None:
        return True
    try:
        if bool(pd.isna(value)):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip() == ""


def _raw_str(value: object) -> str:
    """Return the raw string representation of a cell without mutating non-empty text."""
    if value is None:
        return ""
    try:
        if bool(pd.isna(value)):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value)


def _parse_decimal(value: object) -> Decimal | None:
    """Parse a finite Decimal from a cell value, returning None when invalid or empty."""
    if isinstance(value, bool) or _is_empty(value):
        return None
    text = str(value).strip()
    if "_" in text:
        return None
    try:
        parsed = Decimal(text)
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _format_number(value: Decimal) -> str:
    """Format a Decimal cleanly without scientific notation or redundant trailing zeros."""
    if value == 0:
        return "0"
    if value == value.to_integral_value():
        return str(int(value))
    return format(value, "f").rstrip("0").rstrip(".")


def format_idr(amount: Decimal | int | float) -> str:
    """Format a numeric amount as Indonesian Rupiah (IDR)."""
    value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    sign = "-" if value < 0 else ""
    abs_val = abs(value)
    if abs_val == abs_val.to_integral_value():
        return f"{sign}Rp {int(abs_val):,}"
    return f"{sign}Rp {abs_val:,.2f}"


def compute_expected_total(row: Mapping[str, object]) -> Decimal | None:
    """Compute ``quantity * unit_price - discount_amount + shipping_cost`` if all inputs parse."""
    if any(col not in row for col in _EXPECTED_TOTAL_INPUT_COLUMNS):
        return None

    quantity = _parse_decimal(row["quantity"])
    unit_price = _parse_decimal(row["unit_price"])
    discount_amount = _parse_decimal(row["discount_amount"])
    shipping_cost = _parse_decimal(row["shipping_cost"])

    if (
        quantity is None
        or unit_price is None
        or discount_amount is None
        or shipping_cost is None
    ):
        return None

    return quantity * unit_price - discount_amount + shipping_cost


def parse_order_date(value: object) -> date | None:
    """Parse mixed order date formats strictly into a :class:`datetime.date`.

    Supports ISO dates/timestamps (such as Excel timestamps stringified by openpyxl),
    Excel numeric serial dates, day-first ``DD/MM/YYYY`` / ``DD-MM-YYYY`` / ``DD.MM.YYYY``,
    and English or Indonesian month names (e.g., ``12 Jan 2025``, ``Jan 12, 2025``).
    """
    if isinstance(value, bool) or _is_empty(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()

    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        serial = _parse_decimal(text)
        if serial is not None and _EXCEL_SERIAL_MIN <= serial <= _EXCEL_SERIAL_MAX:
            return _EXCEL_EPOCH + timedelta(days=int(serial))
        return None

    normalized = re.sub(r"\s+", " ", text)
    for pattern, replacement in _INDONESIAN_MONTH_REPLACEMENTS:
        normalized = pattern.sub(replacement, normalized)

    for fmt in _DATE_STRPTIME_FORMATS:
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            continue

    return None


def clean_order_date(value: object) -> str:
    """Return ``YYYY-MM-DD`` when ``value`` is parseable, else preserve raw text untouched."""
    parsed = parse_order_date(value)
    if parsed is not None:
        return parsed.isoformat()
    return _raw_str(value)


def _is_valid_indonesian_mobile(raw_phone: str) -> bool:
    """Return True if raw_phone is a valid Indonesian mobile number (08/+628/628 + 8..12 digits)."""
    cleaned = raw_phone.strip().replace(" ", "").replace("-", "")
    return bool(_ID_MOBILE_RE.fullmatch(cleaned))


def _is_landline_phone(raw_phone: str) -> bool:
    """Return True if raw_phone looks like a landline number (e.g. 021 or +6221)."""
    cleaned = re.sub(r"[\s\-()]+", "", raw_phone.strip())
    return bool(_ID_LANDLINE_RE.fullmatch(cleaned))


def _normalize_phone_key(raw_phone: str) -> str:
    """Return a comparison-only phone key (08... format) without modifying source data."""
    cleaned = raw_phone.strip().replace(" ", "").replace("-", "")
    if re.fullmatch(r"\+628\d{8,12}", cleaned):
        return "0" + cleaned[3:]
    if re.fullmatch(r"628\d{8,12}", cleaned):
        return "0" + cleaned[2:]
    return cleaned


def _is_valid_email(raw_email: str) -> bool:
    """Return True when raw_email matches standard email syntax rules."""
    email = raw_email.strip()
    if not email or re.search(r"\s", email) or ".." in email:
        return False
    parts = email.split("@")
    if len(parts) != 2:
        return False
    local, domain = parts
    if not local or local.startswith(".") or local.endswith("."):
        return False
    if not _EMAIL_LOCAL_RE.fullmatch(local):
        return False
    if "." not in domain or domain.startswith(".") or domain.endswith("."):
        return False
    labels = domain.split(".")
    if any(not _EMAIL_LABEL_RE.fullmatch(label) for label in labels):
        return False
    tld = labels[-1]
    return len(tld) >= 2 and tld.isalpha()


def _row_numbers_for_df(orders_df: pd.DataFrame) -> list[int]:
    """Return original spreadsheet row numbers for every row in orders_df."""
    if orders_df.index.name == "row_number":
        return [int(idx) for idx in orders_df.index]
    return list(range(2, len(orders_df) + 2))


def _iter_rows(orders_df: pd.DataFrame) -> Iterator[tuple[int, dict[str, object]]]:
    """Yield (row_number, row_mapping) tuples without modifying orders_df."""
    columns = [str(col) for col in orders_df.columns]
    use_index = orders_df.index.name == "row_number"
    for pos, row_tuple in enumerate(orders_df.itertuples(index=True, name=None)):
        row_idx = row_tuple[0]
        row_number = int(row_idx) if use_index else pos + 2
        row_map = dict(zip(columns, row_tuple[1:]))
        yield row_number, row_map


def check_r01_duplicate_order_id(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R01 (High): Flag every duplicate non-empty ``order_id`` after the first occurrence."""
    if "order_id" not in orders_df.columns:
        return []

    issues: list[IssueRecord] = []
    first_seen: dict[str, int] = {}

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row["order_id"])
        if _is_empty(raw_order_id):
            continue

        normalized_id = raw_order_id.strip()
        if normalized_id not in first_seen:
            first_seen[normalized_id] = row_number
            continue

        issues.append(
            IssueRecord(
                row_number=row_number,
                order_id=raw_order_id,
                rule_code="R01",
                severity="High",
                column="order_id",
                original_value=raw_order_id,
                expected_value="",
                message=(
                    f"Duplicate order_id '{normalized_id}' "
                    f"(first seen on row {first_seen[normalized_id]})."
                ),
            )
        )

    return issues


def check_r02_total_mismatch(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R02 (High): Flag rows where ``abs(total_amount - expected_total) > 1``.

    Uses ``expected_total = quantity * unit_price - discount_amount + shipping_cost``.
    Rows with empty or non-numeric formula inputs are skipped cleanly.
    """
    if any(col not in orders_df.columns for col in _TOTAL_FORMULA_COLUMNS):
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        expected_total = compute_expected_total(row)
        total_amount = _parse_decimal(row["total_amount"])

        if expected_total is None or total_amount is None:
            continue

        diff = abs(total_amount - expected_total)

        if diff > TOTAL_TOLERANCE:
            raw_order_id = _raw_str(row.get("order_id"))
            raw_total = _raw_str(row["total_amount"])
            expected_str = _format_number(expected_total)
            diff_str = _format_number(diff)
            issues.append(
                IssueRecord(
                    row_number=row_number,
                    order_id=raw_order_id,
                    rule_code="R02",
                    severity="High",
                    column="total_amount",
                    original_value=raw_total,
                    expected_value=expected_str,
                    message=(
                        f"total_amount ({raw_total.strip()}) differs from expected total "
                        f"({expected_str}) by {diff_str} (allowed tolerance <= 1)."
                    ),
                )
            )

    return issues


def check_r03_invalid_quantity(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R03 (High): Flag rows where ``quantity`` is missing, not a whole number, or <= 0."""
    if "quantity" not in orders_df.columns:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row.get("order_id"))
        raw_qty = _raw_str(row["quantity"])

        if _is_empty(row["quantity"]):
            message = "quantity is missing; expected a whole number greater than 0."
        else:
            qty = _parse_decimal(row["quantity"])
            if qty is None:
                message = (
                    f"quantity '{raw_qty}' is not a valid whole number greater than 0."
                )
            elif qty != qty.to_integral_value():
                message = f"quantity '{raw_qty}' is not a whole number."
            elif qty <= 0:
                message = f"quantity '{raw_qty}' must be greater than 0."
            else:
                continue

        issues.append(
            IssueRecord(
                row_number=row_number,
                order_id=raw_order_id,
                rule_code="R03",
                severity="High",
                column="quantity",
                original_value=raw_qty,
                expected_value="",
                message=message,
            )
        )

    return issues


def check_r04_invalid_pricing(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R04 (Medium): Flag negative pricing/cost/discount or discount > quantity * unit_price."""
    negative_cols = ("unit_price", "shipping_cost", "discount_amount")
    has_any_pricing_col = any(col in orders_df.columns for col in negative_cols)
    if not has_any_pricing_col:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row.get("order_id"))

        for col in negative_cols:
            if col not in row:
                continue
            parsed_val = _parse_decimal(row[col])
            if parsed_val is not None and parsed_val < 0:
                raw_val = _raw_str(row[col])
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R04",
                        severity="Medium",
                        column=col,
                        original_value=raw_val,
                        expected_value=">= 0",
                        message=f"{col} ({raw_val.strip()}) cannot be negative.",
                    )
                )

        if (
            "quantity" in row
            and "unit_price" in row
            and "discount_amount" in row
        ):
            quantity = _parse_decimal(row["quantity"])
            unit_price = _parse_decimal(row["unit_price"])
            discount_amount = _parse_decimal(row["discount_amount"])
            if (
                quantity is not None
                and unit_price is not None
                and discount_amount is not None
                and quantity >= 0
                and unit_price >= 0
                and discount_amount >= 0
            ):
                subtotal = quantity * unit_price
                if discount_amount > subtotal:
                    raw_discount = _raw_str(row["discount_amount"])
                    subtotal_str = _format_number(subtotal)
                    issues.append(
                        IssueRecord(
                            row_number=row_number,
                            order_id=raw_order_id,
                            rule_code="R04",
                            severity="Medium",
                            column="discount_amount",
                            original_value=raw_discount,
                            expected_value=f"<= {subtotal_str}",
                            message=(
                                f"discount_amount ({raw_discount.strip()}) exceeds "
                                f"quantity * unit_price ({subtotal_str})."
                            ),
                        )
                    )

    return issues


def check_r05_invalid_order_date(
    orders_df: pd.DataFrame,
    reference_date: date | None = None,
) -> list[IssueRecord]:
    """R05 (Medium): Flag unparseable ``order_date`` values or dates after ``reference_date``."""
    if "order_date" not in orders_df.columns:
        return []

    ref_date = reference_date if reference_date is not None else date.today()
    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_val = row["order_date"]
        if _is_empty(raw_val):
            continue

        raw_order_id = _raw_str(row.get("order_id"))
        raw_date = _raw_str(raw_val)
        parsed = parse_order_date(raw_val)

        if parsed is None:
            issues.append(
                IssueRecord(
                    row_number=row_number,
                    order_id=raw_order_id,
                    rule_code="R05",
                    severity="Medium",
                    column="order_date",
                    original_value=raw_date,
                    expected_value="YYYY-MM-DD",
                    message=f"order_date '{raw_date}' could not be parsed as a valid date.",
                )
            )
        elif parsed > ref_date:
            issues.append(
                IssueRecord(
                    row_number=row_number,
                    order_id=raw_order_id,
                    rule_code="R05",
                    severity="Medium",
                    column="order_date",
                    original_value=raw_date,
                    expected_value=f"<= {ref_date.isoformat()}",
                    message=(
                        f"order_date '{raw_date}' ({parsed.isoformat()}) is in the future "
                        f"(after {ref_date.isoformat()})."
                    ),
                )
            )

    return issues


def check_r06_invalid_contact(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R06 (Medium): Flag non-Indonesian mobile numbers and malformed emails (when present)."""
    has_phone = "customer_phone" in orders_df.columns
    has_email = "customer_email" in orders_df.columns
    if not has_phone and not has_email:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row.get("order_id"))

        if has_phone and not _is_empty(row["customer_phone"]):
            raw_phone = _raw_str(row["customer_phone"])
            if not _is_valid_indonesian_mobile(raw_phone):
                if _is_landline_phone(raw_phone):
                    message = (
                        f"customer_phone '{raw_phone}' is a landline number; "
                        "expected an Indonesian mobile number (08 / +62 / 62 with 10-14 digits)."
                    )
                else:
                    message = (
                        f"customer_phone '{raw_phone}' is not a valid Indonesian mobile number "
                        "(expected 08 / +62 / 62 with 10-14 digits)."
                    )
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R06",
                        severity="Medium",
                        column="customer_phone",
                        original_value=raw_phone,
                        expected_value="",
                        message=message,
                    )
                )

        if has_email and not _is_empty(row["customer_email"]):
            raw_email = _raw_str(row["customer_email"])
            if not _is_valid_email(raw_email):
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R06",
                        severity="Medium",
                        column="customer_email",
                        original_value=raw_email,
                        expected_value="",
                        message=f"customer_email '{raw_email}' is not a valid email address.",
                    )
                )

    return issues


def check_r07_status_conflict(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R07 (High): Flag the five conflicting ``order_status`` + ``payment_status`` patterns."""
    if "order_status" not in orders_df.columns or "payment_status" not in orders_df.columns:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        if _is_empty(row["order_status"]) or _is_empty(row["payment_status"]):
            continue

        raw_order_status = _raw_str(row["order_status"])
        raw_payment_status = _raw_str(row["payment_status"])
        key = (raw_order_status.strip().lower(), raw_payment_status.strip().lower())
        conflict_msg = _R07_STATUS_CONFLICTS.get(key)

        if conflict_msg is not None:
            raw_order_id = _raw_str(row.get("order_id"))
            issues.append(
                IssueRecord(
                    row_number=row_number,
                    order_id=raw_order_id,
                    rule_code="R07",
                    severity="High",
                    column="order_status, payment_status",
                    original_value=(
                        f"order_status={raw_order_status}, payment_status={raw_payment_status}"
                    ),
                    expected_value="",
                    message=conflict_msg,
                )
            )

    return issues


def check_r08_missing_required_values(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R08 (High): Flag empty cells in any required order column."""
    cols_to_check = [col for col in REQUIRED_ORDER_COLUMNS if col in orders_df.columns]
    if not cols_to_check:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row.get("order_id"))
        for col in cols_to_check:
            if _is_empty(row[col]):
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R08",
                        severity="High",
                        column=col,
                        original_value=_raw_str(row[col]),
                        expected_value="",
                        message=f"Required column '{col}' is empty.",
                    )
                )

    return issues


def check_r09_invalid_enums(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R09 (Medium): Flag invalid or non-lowercase status and channel enum values."""
    enum_specs: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("order_status", ALLOWED_ORDER_STATUSES),
        ("payment_status", ALLOWED_PAYMENT_STATUSES),
        ("channel", ALLOWED_CHANNELS),
    )
    active_specs = [
        (col, allowed, set(allowed))
        for col, allowed in enum_specs
        if col in orders_df.columns
    ]
    if not active_specs:
        return []

    issues: list[IssueRecord] = []

    for row_number, row in _iter_rows(orders_df):
        raw_order_id = _raw_str(row.get("order_id"))
        for col, allowed_tuple, allowed_set in active_specs:
            if _is_empty(row[col]):
                continue

            raw_val = _raw_str(row[col])
            trimmed = raw_val.strip()
            canonical = trimmed.lower()

            if canonical not in allowed_set:
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R09",
                        severity="Medium",
                        column=col,
                        original_value=raw_val,
                        expected_value="",
                        message=(
                            f"Invalid {col} '{raw_val}'; "
                            f"allowed values: {', '.join(allowed_tuple)}."
                        ),
                    )
                )
            elif trimmed != canonical:
                issues.append(
                    IssueRecord(
                        row_number=row_number,
                        order_id=raw_order_id,
                        rule_code="R09",
                        severity="Medium",
                        column=col,
                        original_value=raw_val,
                        expected_value=canonical,
                        message=(
                            f"{col} '{raw_val}' requires lowercase formatting ('{canonical}')."
                        ),
                    )
                )

    return issues


@dataclass(frozen=True)
class _R10Entry:
    """Internal row entry used when grouping potential suspicious duplicate orders."""

    row_number: int
    raw_order_id: str
    norm_order_id: str
    raw_phone: str
    raw_product: str
    raw_total: str
    raw_date: str


def check_r10_suspicious_duplicate(orders_df: pd.DataFrame) -> list[IssueRecord]:
    """R10 (Low): Flag rows matching phone + product + total + date under different order_ids."""
    required_cols = ("order_id", "customer_phone", "product_name", "total_amount", "order_date")
    if any(col not in orders_df.columns for col in required_cols):
        return []

    groups: dict[tuple[str, str, str, str], list[_R10Entry]] = {}

    for row_number, row in _iter_rows(orders_df):
        if any(_is_empty(row[col]) for col in required_cols):
            continue

        raw_order_id = _raw_str(row["order_id"])
        raw_phone = _raw_str(row["customer_phone"])
        raw_product = _raw_str(row["product_name"])
        raw_total = _raw_str(row["total_amount"])
        raw_date = _raw_str(row["order_date"])

        parsed_total = _parse_decimal(raw_total)
        total_key = _format_number(parsed_total) if parsed_total is not None else raw_total.strip()
        date_key = clean_order_date(raw_date).strip()

        group_key = (
            _normalize_phone_key(raw_phone),
            raw_product.strip().lower(),
            total_key,
            date_key,
        )
        groups.setdefault(group_key, []).append(
            _R10Entry(
                row_number=row_number,
                raw_order_id=raw_order_id,
                norm_order_id=raw_order_id.strip(),
                raw_phone=raw_phone,
                raw_product=raw_product,
                raw_total=raw_total,
                raw_date=raw_date,
            )
        )

    issues: list[IssueRecord] = []
    for entries in groups.values():
        distinct_order_ids = {entry.norm_order_id for entry in entries}
        if len(distinct_order_ids) <= 1:
            continue

        first = entries[0]
        for entry in entries[1:]:
            issues.append(
                IssueRecord(
                    row_number=entry.row_number,
                    order_id=entry.raw_order_id,
                    rule_code="R10",
                    severity="Low",
                    column="customer_phone, product_name, total_amount, order_date",
                    original_value=(
                        f"{entry.raw_phone} | {entry.raw_product} | "
                        f"{entry.raw_total} | {entry.raw_date}"
                    ),
                    expected_value="",
                    message=(
                        f"Suspicious duplicate for human review: matches row {first.row_number} "
                        f"(order_id '{first.raw_order_id}') on customer_phone, product_name, "
                        "total_amount, and order_date under a different order_id."
                    ),
                )
            )

    return issues


def issues_to_dataframe(issues: Sequence[IssueRecord]) -> pd.DataFrame:
    """Convert IssueRecord items into a sorted DataFrame matching ISSUE_REPORT_COLUMNS."""
    sorted_issues = sorted(
        issues,
        key=lambda issue: (issue.row_number, issue.rule_code, issue.column),
    )
    if not sorted_issues:
        return pd.DataFrame(columns=list(ISSUE_REPORT_COLUMNS))
    return pd.DataFrame(
        [issue.to_dict() for issue in sorted_issues],
        columns=list(ISSUE_REPORT_COLUMNS),
    )


def summarize_validation(
    orders_df: pd.DataFrame,
    issues: Sequence[IssueRecord],
) -> ValidationSummary:
    """Compute dashboard summary metrics from raw orders and flagged issue records."""
    total_orders = len(orders_df)
    total_order_value = Decimal("0")
    unparseable_total_amount_count = 0

    if "total_amount" in orders_df.columns:
        for val in orders_df["total_amount"]:
            parsed = _parse_decimal(val)
            if parsed is None:
                unparseable_total_amount_count += 1
            else:
                total_order_value += parsed

    flagged_rows = {issue.row_number for issue in issues}
    flagged_orders = len(flagged_rows)
    clean_orders = total_orders - flagged_orders
    flagged_pct = (flagged_orders / total_orders * 100.0) if total_orders > 0 else 0.0

    rule_counts: dict[str, int] = {rule.code: 0 for rule in IMPLEMENTED_RULES}
    severity_counts: dict[str, int] = {sev: 0 for sev in SEVERITY_LEVELS}
    for issue in issues:
        rule_counts[issue.rule_code] = rule_counts.get(issue.rule_code, 0) + 1
        severity_counts[issue.severity] = severity_counts.get(issue.severity, 0) + 1

    return ValidationSummary(
        total_orders=total_orders,
        total_order_value=total_order_value,
        clean_orders=clean_orders,
        flagged_orders=flagged_orders,
        flagged_pct=flagged_pct,
        total_issues=len(issues),
        rule_counts=rule_counts,
        severity_counts=severity_counts,
        unparseable_total_amount_count=unparseable_total_amount_count,
    )


def run_validation(
    orders_df: pd.DataFrame,
    reference_date: date | None = None,
) -> ValidationResult:
    """Run all 10 validation rules (R01–R10) on ``orders_df`` without modifying data."""
    all_issues: list[IssueRecord] = []
    all_issues.extend(check_r01_duplicate_order_id(orders_df))
    all_issues.extend(check_r02_total_mismatch(orders_df))
    all_issues.extend(check_r03_invalid_quantity(orders_df))
    all_issues.extend(check_r04_invalid_pricing(orders_df))
    all_issues.extend(check_r05_invalid_order_date(orders_df, reference_date=reference_date))
    all_issues.extend(check_r06_invalid_contact(orders_df))
    all_issues.extend(check_r07_status_conflict(orders_df))
    all_issues.extend(check_r08_missing_required_values(orders_df))
    all_issues.extend(check_r09_invalid_enums(orders_df))
    all_issues.extend(check_r10_suspicious_duplicate(orders_df))

    sorted_issues = tuple(
        sorted(all_issues, key=lambda issue: (issue.row_number, issue.rule_code, issue.column))
    )
    issues_report = issues_to_dataframe(sorted_issues)

    rules_by_row: dict[int, list[str]] = {}
    counts_by_row: dict[int, int] = {}
    for issue in sorted_issues:
        counts_by_row[issue.row_number] = counts_by_row.get(issue.row_number, 0) + 1
        row_rules = rules_by_row.setdefault(issue.row_number, [])
        if issue.rule_code not in row_rules:
            row_rules.append(issue.rule_code)

    row_numbers: list[int] = []
    order_date_clean_col: list[str] = []
    expected_total_col: list[str] = []
    has_order_date = "order_date" in orders_df.columns

    for row_number, row in _iter_rows(orders_df):
        row_numbers.append(row_number)
        order_date_clean_col.append(
            clean_order_date(row["order_date"]) if has_order_date else ""
        )
        expected_val = compute_expected_total(row)
        expected_total_col.append(
            _format_number(expected_val) if expected_val is not None else ""
        )

    validated_orders = orders_df.copy()
    validated_orders["order_date_clean"] = order_date_clean_col
    validated_orders["expected_total"] = expected_total_col
    validated_orders["validation_status"] = [
        "flagged" if rn in counts_by_row else "valid" for rn in row_numbers
    ]
    validated_orders["issue_count"] = [counts_by_row.get(rn, 0) for rn in row_numbers]
    validated_orders["issues_summary"] = [
        ";".join(rules_by_row.get(rn, ())) for rn in row_numbers
    ]

    summary = summarize_validation(orders_df, sorted_issues)
    return ValidationResult(
        validated_orders=validated_orders,
        issues=sorted_issues,
        issues_report=issues_report,
        summary=summary,
    )


def filter_validated_orders(
    validation: ValidationResult,
    *,
    severities: Sequence[str] = (),
    rule_codes: Sequence[str] = (),
    validation_statuses: Sequence[str] = (),
) -> pd.DataFrame:
    """Filter ``validation.validated_orders`` by severity, rule code, and status."""
    df = validation.validated_orders.copy()
    row_numbers = _row_numbers_for_df(df)
    mask = [True] * len(df)

    if severities or rule_codes:
        severity_set = set(severities)
        rule_set = set(rule_codes)
        matching_rows = {
            issue.row_number
            for issue in validation.issues
            if (not severity_set or issue.severity in severity_set)
            and (not rule_set or issue.rule_code in rule_set)
        }
        mask = [m and (rn in matching_rows) for m, rn in zip(mask, row_numbers)]

    if validation_statuses:
        status_set = set(validation_statuses)
        mask = [
            m and (status in status_set)
            for m, status in zip(mask, df["validation_status"])
        ]

    return df.loc[mask].copy()


def validate_orders(
    orders_df: pd.DataFrame,
    reference_date: date | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Validate order business logic and return ``(validated_orders, issues_report)``."""
    result = run_validation(orders_df, reference_date=reference_date)
    return result.validated_orders, result.issues_report
