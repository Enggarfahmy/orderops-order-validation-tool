"""Unit tests for OrderOps Phase 2 & Phase 3 (rules R01–R10, validated_orders, filters)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import unittest

import pandas as pd

from ops.loader import REQUIRED_ORDER_COLUMNS, load_orders
from ops.validator import (
    ISSUE_REPORT_COLUMNS,
    check_r01_duplicate_order_id,
    check_r02_total_mismatch,
    check_r03_invalid_quantity,
    check_r04_invalid_pricing,
    check_r05_invalid_order_date,
    check_r06_invalid_contact,
    check_r07_status_conflict,
    check_r08_missing_required_values,
    check_r09_invalid_enums,
    check_r10_suspicious_duplicate,
    clean_order_date,
    filter_validated_orders,
    format_idr,
    parse_order_date,
    run_validation,
    validate_orders,
)

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"
REF_DATE = date(2026, 12, 1)


def _make_order_row(**overrides: object) -> dict[str, object]:
    """Return a clean baseline order row (expected_total = 2 * 100000 - 10000 + 15000 = 205000)."""
    base: dict[str, object] = {
        "order_id": "ORD-1001",
        "order_date": "2025-11-01",
        "customer_name": "Budi Santoso",
        "customer_phone": "081234567890",
        "customer_email": "budi@example.id",
        "product_name": "Kopi Arabika Gayo 250g",
        "quantity": "2",
        "unit_price": "100000",
        "discount_amount": "10000",
        "shipping_cost": "15000",
        "total_amount": "205000",
        "channel": "tokopedia",
        "order_status": "delivered",
        "payment_status": "paid",
    }
    base.update(overrides)
    return base


def _build_orders_df(
    rows: list[dict[str, object]],
    *,
    row_numbers: list[int] | None = None,
) -> pd.DataFrame:
    """Build an orders DataFrame matching ops.loader's row_number index convention."""
    df = pd.DataFrame(rows)
    if row_numbers is not None:
        df.index = pd.Index(row_numbers, name="row_number")
    else:
        df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df


class TestRuleR01DuplicateOrderId(unittest.TestCase):
    """Tests for R01 (High): duplicate order_id after the first occurrence."""

    def test_clean_unique_order_ids(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1001"),
                _make_order_row(order_id="ORD-1002"),
                _make_order_row(order_id="ORD-1003"),
            ]
        )

        self.assertEqual(check_r01_duplicate_order_id(df), [])

    def test_flags_second_and_third_occurrences_only(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1001"),
                _make_order_row(order_id="ORD-1002"),
                _make_order_row(order_id="ORD-1001"),
                _make_order_row(order_id="ORD-1001"),
            ]
        )

        issues = check_r01_duplicate_order_id(df)

        self.assertEqual(len(issues), 2)
        self.assertEqual([i.row_number for i in issues], [4, 5])
        for issue in issues:
            self.assertEqual(issue.order_id, "ORD-1001")
            self.assertEqual(issue.rule_code, "R01")
            self.assertEqual(issue.severity, "High")
            self.assertEqual(issue.column, "order_id")
            self.assertEqual(issue.original_value, "ORD-1001")
            self.assertEqual(issue.expected_value, "")
            self.assertIn("row 2", issue.message)

    def test_ignores_empty_order_ids_and_detects_whitespace_padded_duplicates(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id=""),
                _make_order_row(order_id="   "),
                _make_order_row(order_id="ORD-2001"),
                _make_order_row(order_id=" ORD-2001 "),
            ]
        )

        issues = check_r01_duplicate_order_id(df)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].row_number, 5)
        self.assertEqual(issues[0].original_value, " ORD-2001 ")


class TestRuleR02TotalMismatch(unittest.TestCase):
    """Tests for R02 (High): abs(total_amount - expected_total) > 1."""

    def test_clean_exact_and_within_plus_minus_one_tolerance(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", total_amount="205000"),
                _make_order_row(order_id="ORD-2", total_amount="205001"),
                _make_order_row(order_id="ORD-3", total_amount="204999"),
            ]
        )

        self.assertEqual(check_r02_total_mismatch(df), [])

    def test_flags_mismatch_greater_than_one_and_records_expected_total(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", total_amount="205002"),
                _make_order_row(
                    order_id="ORD-2",
                    quantity="2",
                    unit_price="150000",
                    discount_amount="20000",
                    shipping_cost="18000",
                    total_amount="310000",
                ),
                _make_order_row(
                    order_id="ORD-3",
                    quantity="1",
                    unit_price="100000",
                    discount_amount="0",
                    shipping_cost="10000",
                    total_amount="105000",
                ),
            ]
        )

        issues = check_r02_total_mismatch(df)

        self.assertEqual(len(issues), 3)
        self.assertEqual(issues[0].row_number, 2)
        self.assertEqual(issues[0].rule_code, "R02")
        self.assertEqual(issues[0].severity, "High")
        self.assertEqual(issues[0].column, "total_amount")
        self.assertEqual(issues[0].original_value, "205002")
        self.assertEqual(issues[0].expected_value, "205000")

        self.assertEqual(issues[1].row_number, 3)
        self.assertEqual(issues[1].original_value, "310000")
        self.assertEqual(issues[1].expected_value, "298000")

        self.assertEqual(issues[2].row_number, 4)
        self.assertEqual(issues[2].original_value, "105000")
        self.assertEqual(issues[2].expected_value, "110000")

    def test_skips_unparseable_operands_and_preserves_decimal_expected_total(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-BAD", quantity="abc", total_amount="205000"),
                _make_order_row(order_id="ORD-EMPTY", shipping_cost="", total_amount="205000"),
                _make_order_row(
                    order_id="ORD-DEC",
                    quantity="1.5",
                    unit_price="10000",
                    discount_amount="0",
                    shipping_cost="5000",
                    total_amount="25000",
                ),
            ]
        )

        issues = check_r02_total_mismatch(df)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].row_number, 4)
        self.assertEqual(issues[0].order_id, "ORD-DEC")
        self.assertEqual(issues[0].expected_value, "20000")


class TestRuleR03InvalidQuantity(unittest.TestCase):
    """Tests for R03 (High): quantity missing, not a whole number, or <= 0."""

    def test_clean_positive_whole_quantities(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", quantity="1"),
                _make_order_row(order_id="ORD-2", quantity="15"),
                _make_order_row(order_id="ORD-3", quantity="2.0"),
            ]
        )

        self.assertEqual(check_r03_invalid_quantity(df), [])

    def test_flags_missing_fractional_zero_negative_and_non_numeric_quantities(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-MISSING", quantity=""),
                _make_order_row(order_id="ORD-FRAC", quantity="1.5"),
                _make_order_row(order_id="ORD-ZERO", quantity="0"),
                _make_order_row(order_id="ORD-NEG", quantity="-3"),
                _make_order_row(order_id="ORD-TEXT", quantity="two"),
                _make_order_row(order_id="ORD-NAN", quantity="NaN"),
            ]
        )

        issues = check_r03_invalid_quantity(df)

        self.assertEqual(len(issues), 6)
        self.assertEqual([i.row_number for i in issues], [2, 3, 4, 5, 6, 7])
        for issue in issues:
            self.assertEqual(issue.rule_code, "R03")
            self.assertEqual(issue.severity, "High")
            self.assertEqual(issue.column, "quantity")
            self.assertEqual(issue.expected_value, "")


class TestRuleR04InvalidPricing(unittest.TestCase):
    """Tests for R04 (Medium): negative price/shipping/discount or discount > subtotal."""

    def test_clean_pricing_including_zero_shipping_and_full_discount(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(
                    order_id="ORD-1",
                    quantity="2",
                    unit_price="100000",
                    discount_amount="200000",
                    shipping_cost="0",
                    total_amount="0",
                ),
            ]
        )

        self.assertEqual(check_r04_invalid_pricing(df), [])

    def test_flags_negative_values_and_excess_discount_without_spurious_subtotal_flag(
        self,
    ) -> None:
        df = _build_orders_df(
            [
                # Negative unit_price with discount=0 should flag ONLY unit_price (not discount > subtotal)
                _make_order_row(order_id="ORD-NEG-PRICE", unit_price="-5000", discount_amount="0"),
                _make_order_row(order_id="ORD-NEG-SHIP", shipping_cost="-15000"),
                _make_order_row(order_id="ORD-NEG-DISC", discount_amount="-1000"),
                _make_order_row(
                    order_id="ORD-EXCESS-DISC",
                    quantity="2",
                    unit_price="50000",
                    discount_amount="120000",
                ),
            ]
        )

        issues = check_r04_invalid_pricing(df)

        self.assertEqual(len(issues), 4)
        self.assertEqual(
            [(i.row_number, i.column, i.severity, i.expected_value) for i in issues],
            [
                (2, "unit_price", "Medium", ">= 0"),
                (3, "shipping_cost", "Medium", ">= 0"),
                (4, "discount_amount", "Medium", ">= 0"),
                (5, "discount_amount", "Medium", "<= 100000"),
            ],
        )
        for issue in issues:
            self.assertEqual(issue.rule_code, "R04")


class TestRuleR05OrderDateAndCleaning(unittest.TestCase):
    """Tests for R05 (Medium): mixed date cleaning plus invalid/future date flagging."""

    def test_parses_mixed_formats_and_excel_timestamps_to_iso(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", order_date="2025-01-12"),
                _make_order_row(order_id="ORD-2", order_date="12/01/2025"),
                _make_order_row(order_id="ORD-3", order_date="12-01-2025"),
                _make_order_row(order_id="ORD-4", order_date="12 Jan 2025"),
                _make_order_row(order_id="ORD-5", order_date="Jan 12, 2025"),
                _make_order_row(order_id="ORD-6", order_date="2025-01-12 08:30:00"),
                _make_order_row(order_id="ORD-7", order_date="45669"),  # Excel serial 2025-01-12
                _make_order_row(order_id="ORD-8", order_date=datetime(2025, 1, 12, 14, 0)),
            ]
        )

        issues = check_r05_invalid_order_date(df, reference_date=REF_DATE)

        self.assertEqual(issues, [])
        for raw_val in df["order_date"]:
            self.assertEqual(clean_order_date(raw_val), "2025-01-12")
        self.assertEqual(parse_order_date("12 Agu 2025"), date(2025, 8, 12))

    def test_flags_unparseable_and_future_dates_while_preserving_original_values(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-BAD-STR", order_date="not-a-date"),
                _make_order_row(order_id="ORD-US-MONTH", order_date="01/25/2025"),
                _make_order_row(order_id="ORD-FUTURE", order_date="2027-01-01"),
            ]
        )

        issues = check_r05_invalid_order_date(df, reference_date=REF_DATE)
        result = run_validation(df, reference_date=REF_DATE)

        self.assertEqual(len(issues), 3)
        self.assertEqual(
            [(i.row_number, i.rule_code, i.severity, i.original_value) for i in issues],
            [
                (2, "R05", "Medium", "not-a-date"),
                (3, "R05", "Medium", "01/25/2025"),
                (4, "R05", "Medium", "2027-01-01"),
            ],
        )
        # Unparseable dates keep original string in order_date_clean; original column untouched
        self.assertEqual(result.validated_orders.loc[2, "order_date"], "not-a-date")
        self.assertEqual(result.validated_orders.loc[2, "order_date_clean"], "not-a-date")
        self.assertEqual(result.validated_orders.loc[3, "order_date_clean"], "01/25/2025")
        self.assertEqual(result.validated_orders.loc[4, "order_date_clean"], "2027-01-01")


class TestRuleR06ContactValidation(unittest.TestCase):
    """Tests for R06 (Medium): Indonesian mobile phones and optional customer_email."""

    def test_clean_indonesian_mobile_variants_and_valid_emails(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", customer_phone="081234567890", customer_email="a@b.co.id"),
                _make_order_row(order_id="ORD-2", customer_phone="+62 812-3456-7890", customer_email=""),
                _make_order_row(order_id="ORD-3", customer_phone="62 857 1122 3344", customer_email="user+tag@shop.id"),
            ]
        )

        self.assertEqual(check_r06_invalid_contact(df), [])

    def test_flags_landline_phones_never_rewrites_and_skips_missing_email_column(self) -> None:
        df_with_email = _build_orders_df(
            [
                _make_order_row(order_id="ORD-LANDLINE", customer_phone="021-5551234", customer_email="valid@example.id"),
                _make_order_row(order_id="ORD-LANDLINE-62", customer_phone="+62215551234", customer_email="bad-email"),
                _make_order_row(order_id="ORD-SHORT-MOBILE", customer_phone="0812345", customer_email="valid@example.id"),
            ]
        )
        snapshot = df_with_email.copy(deep=True)

        issues = check_r06_invalid_contact(df_with_email)
        pd.testing.assert_frame_equal(df_with_email, snapshot)

        self.assertEqual(len(issues), 4)
        self.assertEqual(
            [(i.row_number, i.column, i.original_value, i.severity) for i in issues],
            [
                (2, "customer_phone", "021-5551234", "Medium"),
                (3, "customer_phone", "+62215551234", "Medium"),
                (3, "customer_email", "bad-email", "Medium"),
                (4, "customer_phone", "0812345", "Medium"),
            ],
        )
        self.assertIn("landline", issues[0].message.lower())
        self.assertIn("landline", issues[1].message.lower())

        # When customer_email column does not exist, skip email checks silently
        df_no_email_col = df_with_email.drop(columns=["customer_email"])
        issues_no_email = check_r06_invalid_contact(df_no_email_col)
        self.assertEqual(len(issues_no_email), 3)
        self.assertTrue(all(i.column == "customer_phone" for i in issues_no_email))


class TestRuleR07StatusConflicts(unittest.TestCase):
    """Tests for R07 (High): the 5 status conflict patterns and valid non-conflicts."""

    def test_cod_delivered_and_other_valid_pairs_are_not_flagged(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-COD", order_status="delivered", payment_status="cod_pending"),
                _make_order_row(order_id="ORD-1", order_status="cancelled", payment_status="refunded"),
                _make_order_row(order_id="ORD-2", order_status="cancelled", payment_status="unpaid"),
                _make_order_row(order_id="ORD-3", order_status="pending", payment_status="unpaid"),
                _make_order_row(order_id="ORD-4", order_status="returned", payment_status="refunded"),
            ]
        )

        self.assertEqual(check_r07_status_conflict(df), [])

    def test_flags_all_five_conflict_patterns(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", order_status="cancelled", payment_status="paid"),
                _make_order_row(order_id="ORD-2", order_status="delivered", payment_status="unpaid"),
                _make_order_row(order_id="ORD-3", order_status="returned", payment_status="paid"),
                _make_order_row(order_id="ORD-4", order_status="shipped", payment_status="failed"),
                _make_order_row(order_id="ORD-5", order_status="confirmed", payment_status="refunded"),
                _make_order_row(order_id="ORD-6", order_status="shipped", payment_status="refunded"),
                _make_order_row(order_id="ORD-7", order_status="delivered", payment_status="refunded"),
            ]
        )

        issues = check_r07_status_conflict(df)

        self.assertEqual(len(issues), 7)
        self.assertEqual([i.row_number for i in issues], [2, 3, 4, 5, 6, 7, 8])
        for issue in issues:
            self.assertEqual(issue.rule_code, "R07")
            self.assertEqual(issue.severity, "High")


class TestRuleR08EmptyRequiredCell(unittest.TestCase):
    """Tests for R08 (High): empty cell in any required order column."""

    def test_clean_ignores_empty_or_absent_optional_customer_email(self) -> None:
        df_with_empty_email = _build_orders_df(
            [_make_order_row(order_id="ORD-1", customer_email="", extra_notes="")]
        )
        df_without_email_col = df_with_empty_email.drop(columns=["customer_email"])

        self.assertEqual(check_r08_missing_required_values(df_with_empty_email), [])
        self.assertEqual(check_r08_missing_required_values(df_without_email_col), [])

    def test_flags_empty_and_whitespace_cells_across_required_columns(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", customer_phone="", channel="   "),
                _make_order_row(order_id="", product_name=" "),
            ]
        )

        issues = check_r08_missing_required_values(df)

        self.assertEqual(len(issues), 4)
        self.assertEqual(
            [(i.row_number, i.column, i.original_value) for i in issues],
            [
                (2, "customer_phone", ""),
                (2, "channel", "   "),
                (3, "order_id", ""),
                (3, "product_name", " "),
            ],
        )

    def test_preserves_original_spreadsheet_row_numbers_from_loader(self) -> None:
        header = ",".join((*REQUIRED_ORDER_COLUMNS, "customer_email"))
        row_2 = ",".join(
            str(_make_order_row(order_id="ORD-1")[c])
            for c in (*REQUIRED_ORDER_COLUMNS, "customer_email")
        )
        row_4 = ",".join(
            str(_make_order_row(order_id="ORD-2", customer_name="")[c])
            for c in (*REQUIRED_ORDER_COLUMNS, "customer_email")
        )
        csv_bytes = f"{header}\n{row_2}\n\n{row_4}\n".encode("utf-8")

        loaded = load_orders(csv_bytes, "blank_row_orders.csv")
        assert loaded.df is not None

        issues = check_r08_missing_required_values(loaded.df)

        row_3_cols = [i.column for i in issues if i.row_number == 3]
        row_4_cols = [i.column for i in issues if i.row_number == 4]
        self.assertEqual(len(row_3_cols), len(REQUIRED_ORDER_COLUMNS))
        self.assertEqual(row_4_cols, ["customer_name"])


class TestRuleR09InvalidEnums(unittest.TestCase):
    """Tests for R09 (Medium): order_status, payment_status, and channel enums."""

    def test_clean_lowercase_allowed_enums(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", channel="shopee", order_status="pending", payment_status="unpaid"),
                _make_order_row(order_id="ORD-2", channel="tiktok_shop", order_status="confirmed", payment_status="paid"),
                _make_order_row(order_id="ORD-3", channel="whatsapp", order_status="shipped", payment_status="failed"),
                _make_order_row(order_id="ORD-4", channel="offline", order_status="delivered", payment_status="cod_pending"),
                _make_order_row(order_id="ORD-5", channel="tokopedia", order_status="cancelled", payment_status="refunded"),
            ]
        )

        self.assertEqual(check_r09_invalid_enums(df), [])

    def test_flags_unknown_enums_and_values_needing_case_fixing(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-CASE", channel="Tokopedia", order_status="Delivered", payment_status="PAID"),
                _make_order_row(order_id="ORD-UNKNOWN", channel="lazada", order_status="lost", payment_status="crypto"),
            ]
        )

        issues = check_r09_invalid_enums(df)

        self.assertEqual(len(issues), 6)
        self.assertEqual(
            [(i.row_number, i.column, i.original_value, i.expected_value, i.severity) for i in issues],
            [
                (2, "order_status", "Delivered", "delivered", "Medium"),
                (2, "payment_status", "PAID", "paid", "Medium"),
                (2, "channel", "Tokopedia", "tokopedia", "Medium"),
                (3, "order_status", "lost", "", "Medium"),
                (3, "payment_status", "crypto", "", "Medium"),
                (3, "channel", "lazada", "", "Medium"),
            ],
        )


class TestRuleR10SuspiciousDuplicates(unittest.TestCase):
    """Tests for R10 (Low): matching phone+product+total+date under different order_ids."""

    def test_clean_different_orders_and_same_order_id_not_flagged_by_r10(self) -> None:
        df = _build_orders_df(
            [
                _make_order_row(order_id="ORD-1", order_date="2025-11-01"),
                # Exact same order_id -> handled by R01, NOT R10
                _make_order_row(order_id="ORD-1", order_date="2025-11-01"),
                # Different date -> not suspicious duplicate
                _make_order_row(order_id="ORD-2", order_date="2025-11-02"),
            ]
        )

        self.assertEqual(check_r10_suspicious_duplicate(df), [])

    def test_flags_rows_after_first_with_different_order_ids_including_phone_date_variants(
        self,
    ) -> None:
        df = _build_orders_df(
            [
                _make_order_row(
                    order_id="ORD-100",
                    customer_phone="+62 812-3456-7890",
                    order_date="12/01/2025",
                ),
                _make_order_row(
                    order_id="ORD-101",
                    customer_phone="081234567890",
                    order_date="12 Jan 2025",
                ),
                _make_order_row(
                    order_id="ORD-102",
                    customer_phone="6281234567890",
                    order_date="2025-01-12",
                ),
            ]
        )

        issues = check_r10_suspicious_duplicate(df)

        self.assertEqual(len(issues), 2)
        self.assertEqual(
            [(i.row_number, i.order_id, i.rule_code, i.severity) for i in issues],
            [
                (3, "ORD-101", "R10", "Low"),
                (4, "ORD-102", "R10", "Low"),
            ],
        )
        self.assertIn("ORD-100", issues[0].message)


class TestValidationOrchestrationFiltersAndSampleFiles(unittest.TestCase):
    """Tests for validated_orders schema, UI filters, summary metrics, and sample CSVs."""

    def test_validated_orders_schema_immutability_and_filters(self) -> None:
        raw_df = _build_orders_df(
            [
                # Row 2: clean order with mixed date format
                _make_order_row(order_id="ORD-1", order_date="12/01/2025", total_amount="205000"),
                # Row 3: R03 (missing quantity) + R08 (empty quantity) -> High
                _make_order_row(order_id="ORD-2", quantity="", total_amount="150000"),
                # Row 4: R01 (duplicate) + R02 (total mismatch) + R09 (case) -> High + Medium
                _make_order_row(order_id="ORD-1", channel="Tokopedia", total_amount="220000"),
                # Row 5: R10 (suspicious duplicate matching ORD-1) -> Low
                _make_order_row(order_id="ORD-3", order_date="12 Jan 2025", total_amount="205000"),
                # Row 6: R08 (empty phone) + invalid total_amount text (excluded from IDR sum)
                _make_order_row(order_id="ORD-4", customer_phone="", total_amount="not-a-number"),
            ]
        )
        snapshot = raw_df.copy(deep=True)

        validated_df, issues_df = validate_orders(raw_df, reference_date=REF_DATE)
        result = run_validation(raw_df, reference_date=REF_DATE)

        # Original columns & values remain untouched
        pd.testing.assert_frame_equal(raw_df, snapshot)
        self.assertEqual(list(issues_df.columns), list(ISSUE_REPORT_COLUMNS))
        self.assertEqual(
            list(validated_df.columns[-5:]),
            [
                "order_date_clean",
                "expected_total",
                "validation_status",
                "issue_count",
                "issues_summary",
            ],
        )
        self.assertEqual(
            validated_df["order_date_clean"].tolist(),
            ["2025-01-12", "2025-11-01", "2025-11-01", "2025-01-12", "2025-11-01"],
        )
        self.assertEqual(
            validated_df["expected_total"].tolist(),
            ["205000", "", "205000", "205000", "205000"],
        )
        self.assertEqual(
            validated_df["validation_status"].tolist(),
            ["valid", "flagged", "flagged", "flagged", "flagged"],
        )
        self.assertEqual(validated_df["issue_count"].tolist(), [0, 2, 3, 1, 1])
        self.assertEqual(
            validated_df["issues_summary"].tolist(),
            ["", "R03;R08", "R01;R02;R09", "R10", "R08"],
        )

        summary = result.summary
        self.assertEqual(summary.total_orders, 5)
        self.assertEqual(summary.clean_orders, 1)
        self.assertEqual(summary.flagged_orders, 4)
        self.assertAlmostEqual(summary.flagged_pct, 80.0)
        self.assertEqual(summary.total_issues, 7)
        self.assertEqual(summary.severity_counts, {"High": 5, "Medium": 1, "Low": 1})
        self.assertEqual(summary.total_order_value, Decimal("780000"))
        self.assertEqual(summary.unparseable_total_amount_count, 1)
        self.assertEqual(format_idr(summary.total_order_value), "Rp 780,000")

        # Filter checks
        self.assertEqual(
            filter_validated_orders(result, validation_statuses=["valid"])["order_id"].tolist(),
            ["ORD-1"],
        )
        self.assertEqual(
            filter_validated_orders(result, severities=["Low"])["order_id"].tolist(),
            ["ORD-3"],
        )
        self.assertEqual(
            filter_validated_orders(result, rule_codes=["R09"])["order_id"].tolist(),
            ["ORD-1"],
        )
        self.assertEqual(
            filter_validated_orders(result, severities=["Medium"], rule_codes=["R10"]).empty,
            True,
        )

    def test_empty_orders_dataframe_summary_has_zero_values(self) -> None:
        empty_df = _build_orders_df([])

        result = run_validation(empty_df, reference_date=REF_DATE)

        self.assertEqual(result.summary.total_orders, 0)
        self.assertEqual(result.summary.clean_orders, 0)
        self.assertEqual(result.summary.flagged_orders, 0)
        self.assertEqual(result.summary.flagged_pct, 0.0)
        self.assertEqual(result.summary.total_order_value, Decimal("0"))
        self.assertEqual(
            result.summary.rule_counts,
            {f"R{i:02d}": 0 for i in range(1, 11)},
        )
        self.assertEqual(result.summary.severity_counts, {"High": 0, "Medium": 0, "Low": 0})
        self.assertTrue(result.issues_report.empty)

    def test_sample_data_files_validate_as_expected(self) -> None:
        sample = load_orders(
            (SAMPLE_DIR / "sample_orders.csv").read_bytes(),
            "sample_orders.csv",
        )
        assert sample.df is not None
        res_sample = run_validation(sample.df, reference_date=REF_DATE)
        self.assertEqual(res_sample.summary.total_orders, 1000)
        self.assertEqual(res_sample.summary.clean_orders, 806)
        self.assertEqual(res_sample.summary.flagged_orders, 194)
        self.assertEqual(
            res_sample.summary.rule_counts,
            {
                "R01": 25,
                "R02": 40,
                "R03": 15,
                "R04": 12,
                "R05": 15,
                "R06": 20,
                "R07": 25,
                "R08": 20,
                "R09": 12,
                "R10": 10,
            },
        )

        messy = load_orders(
            (SAMPLE_DIR / "sample_orders_messy.csv").read_bytes(),
            "sample_orders_messy.csv",
        )
        assert messy.df is not None
        res_messy = run_validation(messy.df, reference_date=REF_DATE)
        self.assertEqual(res_messy.summary.total_orders, 15)
        self.assertEqual(res_messy.summary.clean_orders, 3)
        self.assertEqual(res_messy.summary.flagged_orders, 12)
        self.assertEqual(
            res_messy.summary.rule_counts,
            {
                "R01": 1,
                "R02": 1,
                "R03": 1,
                "R04": 1,
                "R05": 2,
                "R06": 2,
                "R07": 1,
                "R08": 1,
                "R09": 1,
                "R10": 1,
            },
        )
        self.assertEqual(
            res_messy.summary.severity_counts,
            {"High": 5, "Medium": 6, "Low": 1},
        )


if __name__ == "__main__":
    unittest.main()
