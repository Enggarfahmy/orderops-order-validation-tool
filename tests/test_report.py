"""Unit tests for OrderOps Phase 6 (4-sheet Excel report builder)."""

from __future__ import annotations

from datetime import date, datetime
import io
from pathlib import Path
import re
import unittest

import openpyxl
import pandas as pd

from ops.loader import REQUIRED_ORDER_COLUMNS, load_orders, load_payments
from ops.reconcile import RECONCILIATION_COLUMNS, reconcile_orders_and_payments
from ops.report import (
    RECONCILIATION_SKIPPED_MESSAGE,
    REPORT_ISSUE_ACTION,
    REPORT_ISSUE_COLUMNS,
    REPORT_SHEET_NAMES,
    SUMMARY_COLUMNS,
    build_excel_report,
    format_report_filename,
    generate_report,
)
from ops.validator import IMPLEMENTED_RULES, run_validation

REF_DATE = date(2026, 12, 1)
GENERATED_AT = datetime(2026, 12, 3, 9, 5)
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _make_orders_df(
    rows: list[dict[str, str]],
    *,
    row_numbers: list[int] | None = None,
) -> pd.DataFrame:
    full_rows: list[dict[str, str]] = []
    for idx, row in enumerate(rows, start=1):
        base = {
            "order_id": f"ORD-{1000 + idx}",
            "order_date": "2026-11-10",
            "customer_name": f"Pelanggan {idx}",
            "customer_phone": f"08120000{idx:04d}",
            "customer_email": f"pelanggan{idx}@example.id",
            "product_name": f"Produk {idx}",
            "quantity": "2",
            "unit_price": "100000",
            "discount_amount": "10000",
            "shipping_cost": "15000",
            "total_amount": "205000",
            "channel": "tokopedia",
            "order_status": "delivered",
            "payment_status": "paid",
        }
        base.update(row)
        full_rows.append(base)
    df = pd.DataFrame(full_rows, dtype=str)
    if row_numbers is not None:
        df.index = pd.Index(row_numbers, name="row_number")
    else:
        df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df


def _make_payments_df(rows: list[dict[str, str]]) -> pd.DataFrame:
    columns = [
        "payment_id",
        "order_id",
        "payment_date",
        "payment_amount",
        "payment_method",
        "payment_status",
    ]
    full_rows: list[dict[str, str]] = []
    for idx, row in enumerate(rows, start=1):
        base = {
            "payment_id": f"PAY-{5000 + idx}",
            "order_id": f"ORD-{1000 + idx}",
            "payment_date": "2026-11-10",
            "payment_amount": "205000",
            "payment_method": "QRIS",
            "payment_status": "success",
        }
        base.update(row)
        full_rows.append(base)
    return pd.DataFrame(full_rows, columns=columns, dtype=str)


class TestExcelReportBuilder(unittest.TestCase):
    """Tests covering Phase 6 4-sheet Excel report generation."""

    def test_workbook_contains_exact_four_sheets_and_valid_xlsx_bytes(self) -> None:
        orders_df = _make_orders_df([{"order_id": "ORD-1"}])
        validation = run_validation(orders_df, reference_date=REF_DATE)

        report_bytes, filename = generate_report(
            validation,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )

        self.assertIsInstance(report_bytes, bytes)
        self.assertGreater(len(report_bytes), 0)
        self.assertEqual(filename, "orderops_report_20261203_0905.xlsx")

        wb = openpyxl.load_workbook(io.BytesIO(report_bytes))
        try:
            self.assertEqual(wb.sheetnames, list(REPORT_SHEET_NAMES))
        finally:
            wb.close()

    def test_validated_orders_sheet_preserves_f3_table_row_numbers_and_raw_values(
        self,
    ) -> None:
        orders_df = _make_orders_df(
            [
                {
                    "order_id": "ORD-1",
                    "order_date": "12/01/2025",
                    "customer_phone": "081234567890",
                    "customer_name": "=HYPERLINK(\"http://example.com\",\"Click\")",
                },
                {
                    "order_id": "ORD-2",
                    "order_date": "2026-11-15",
                    "customer_phone": "+6285711223344",
                    "total_amount": "199000",
                },
            ],
            row_numbers=[2, 5],
        )
        validation = run_validation(orders_df, reference_date=REF_DATE)
        validated_before = validation.validated_orders.copy()
        issues_before = validation.issues_report.copy()

        report_bytes, _ = generate_report(
            validation,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )

        # Ensure input DataFrames were not mutated
        pd.testing.assert_frame_equal(validation.validated_orders, validated_before)
        pd.testing.assert_frame_equal(validation.issues_report, issues_before)

        wb = openpyxl.load_workbook(io.BytesIO(report_bytes), data_only=False)
        try:
            ws = wb["validated_orders"]
            headers = [cell.value for cell in ws[1]]
            self.assertEqual(headers[0], "row_number")
            for col in REQUIRED_ORDER_COLUMNS:
                self.assertIn(col, headers)
            for f3_col in (
                "order_date_clean",
                "expected_total",
                "validation_status",
                "issue_count",
                "issues_summary",
            ):
                self.assertIn(f3_col, headers)

            row_num_idx = headers.index("row_number") + 1
            phone_idx = headers.index("customer_phone") + 1
            name_idx = headers.index("customer_name") + 1
            clean_date_idx = headers.index("order_date_clean") + 1
            expected_total_idx = headers.index("expected_total") + 1
            status_idx = headers.index("validation_status") + 1

            self.assertEqual(ws.cell(row=2, column=row_num_idx).value, 2)
            self.assertEqual(ws.cell(row=3, column=row_num_idx).value, 5)
            self.assertEqual(ws.cell(row=2, column=phone_idx).value, "081234567890")
            self.assertEqual(ws.cell(row=2, column=name_idx).data_type, "s")
            self.assertEqual(ws.cell(row=2, column=clean_date_idx).value, "2025-01-12")
            self.assertEqual(ws.cell(row=3, column=expected_total_idx).value, "205000")
            self.assertEqual(ws.cell(row=2, column=status_idx).value, "valid")
            self.assertEqual(ws.cell(row=3, column=status_idx).value, "flagged")
        finally:
            wb.close()

    def test_issues_report_sheet_schema_and_action_always_flagged(self) -> None:
        # Messy rows with multiple issues (R01, R02, R09)
        messy_orders = _make_orders_df(
            [
                {
                    "order_id": "ORD-10",
                    "total_amount": "205000",
                    "channel": "tokopedia",
                },
                {
                    "order_id": "ORD-10",
                    "total_amount": "999999",
                    "channel": "Tokopedia",
                },
            ]
        )
        validation_flagged = run_validation(messy_orders, reference_date=REF_DATE)
        self.assertGreater(len(validation_flagged.issues_report), 0)

        bytes_flagged, _ = generate_report(
            validation_flagged,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )
        sheet_df = pd.read_excel(
            io.BytesIO(bytes_flagged),
            sheet_name="issues_report",
            dtype=str,
            keep_default_na=False,
        )
        self.assertEqual(list(sheet_df.columns), list(REPORT_ISSUE_COLUMNS))
        self.assertEqual(len(sheet_df), len(validation_flagged.issues_report))
        self.assertTrue((sheet_df["action"] == REPORT_ISSUE_ACTION).all())
        self.assertEqual(
            sheet_df["row_number"].tolist(),
            [str(v) for v in validation_flagged.issues_report["row_number"].tolist()],
        )
        self.assertEqual(
            sheet_df["rule_code"].tolist(),
            validation_flagged.issues_report["rule_code"].tolist(),
        )

        # Clean orders -> zero issues, headers still present with 0 data rows
        clean_orders = _make_orders_df([{"order_id": "ORD-CLEAN"}])
        validation_clean = run_validation(clean_orders, reference_date=REF_DATE)
        self.assertEqual(len(validation_clean.issues_report), 0)

        bytes_clean, _ = generate_report(
            validation_clean,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )
        empty_sheet_df = pd.read_excel(
            io.BytesIO(bytes_clean),
            sheet_name="issues_report",
        )
        self.assertEqual(list(empty_sheet_df.columns), list(REPORT_ISSUE_COLUMNS))
        self.assertEqual(len(empty_sheet_df), 0)

    def test_reconciliation_sheet_with_payments_and_when_skipped(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-M", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-X", "total_amount": "150000", "payment_status": "paid"},
                {"order_id": "ORD-P", "total_amount": "200000", "payment_status": "paid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "PAY-1", "order_id": "ORD-M", "payment_amount": "100000", "payment_status": "success"},
                {"payment_id": "PAY-2", "order_id": "ORD-X", "payment_amount": "140000", "payment_status": "success"},
                {"payment_id": "PAY-3", "order_id": "ORD-O", "payment_amount": "50000", "payment_status": "success"},
            ]
        )
        validation = run_validation(orders_df, reference_date=REF_DATE)
        recon_df = reconcile_orders_and_payments(validation.validated_orders, payments_df)
        recon_before = recon_df.copy()

        # Case 1: with payments
        bytes_with_payments, _ = generate_report(
            validation,
            reconciliation=recon_df,
            generated_at=GENERATED_AT,
        )
        pd.testing.assert_frame_equal(recon_df, recon_before)

        wb = openpyxl.load_workbook(io.BytesIO(bytes_with_payments))
        try:
            ws = wb["reconciliation"]
            headers = [cell.value for cell in ws[1]]
            self.assertEqual(headers, list(RECONCILIATION_COLUMNS))
            self.assertEqual(ws.max_row, 5)  # 1 header + 4 groups
            groups_written = [ws.cell(row=r, column=2).value for r in range(2, 6)]
            self.assertEqual(
                groups_written,
                ["matched", "amount_mismatch", "paid_no_record", "orphan_payment"],
            )
            self.assertIn("Rp", ws.cell(row=2, column=3).number_format)
            self.assertIn("Rp", ws.cell(row=2, column=4).number_format)
            self.assertIn("Rp", ws.cell(row=2, column=5).number_format)
        finally:
            wb.close()

        # Case 2: skipped (no payments uploaded -> None)
        bytes_skipped, _ = generate_report(
            validation,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )
        wb_skipped = openpyxl.load_workbook(io.BytesIO(bytes_skipped))
        try:
            ws_skipped = wb_skipped["reconciliation"]
            self.assertEqual(ws_skipped.max_row, 2)
            self.assertEqual(
                ws_skipped.cell(row=2, column=1).value,
                RECONCILIATION_SKIPPED_MESSAGE,
            )
        finally:
            wb_skipped.close()

        # Case 3: payments uploaded, 0 reconciliation findings
        empty_recon = pd.DataFrame(columns=list(RECONCILIATION_COLUMNS))
        bytes_empty_recon, _ = generate_report(
            validation,
            reconciliation=empty_recon,
            generated_at=GENERATED_AT,
        )
        empty_recon_sheet = pd.read_excel(
            io.BytesIO(bytes_empty_recon),
            sheet_name="reconciliation",
        )
        self.assertEqual(list(empty_recon_sheet.columns), list(RECONCILIATION_COLUMNS))
        self.assertEqual(len(empty_recon_sheet), 0)

    def test_summary_sheet_with_reconciliation_and_when_skipped(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-1", "total_amount": "205000", "payment_status": "paid"},
                {"order_id": "ORD-2", "total_amount": "199000", "payment_status": "paid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "PAY-1", "order_id": "ORD-1", "payment_amount": "205000", "payment_status": "success"},
            ]
        )
        validation = run_validation(orders_df, reference_date=REF_DATE)
        recon_df = reconcile_orders_and_payments(validation.validated_orders, payments_df)

        # With reconciliation
        bytes_full, _ = generate_report(
            validation,
            reconciliation=recon_df,
            generated_at=GENERATED_AT,
        )
        summary_full = pd.read_excel(
            io.BytesIO(bytes_full),
            sheet_name="summary",
            keep_default_na=False,
        )
        self.assertEqual(list(summary_full.columns), list(SUMMARY_COLUMNS))

        metrics_full = dict(zip(summary_full["metric"], summary_full["value"]))
        self.assertEqual(metrics_full["Processing Date"], "2026-12-03")
        self.assertEqual(metrics_full["Total Orders"], 2)
        self.assertEqual(metrics_full["Total Order Value (IDR)"], "Rp 404,000")
        self.assertEqual(metrics_full["Clean Orders"], 1)
        self.assertEqual(metrics_full["Flagged Orders"], 1)
        self.assertEqual(metrics_full["% Flagged"], "50.0%")
        self.assertEqual(metrics_full["Total Issues"], 1)
        self.assertEqual(metrics_full["High Severity Issues"], 1)
        self.assertEqual(metrics_full["Medium Severity Issues"], 0)
        self.assertEqual(metrics_full["Low Severity Issues"], 0)
        self.assertEqual(metrics_full["Reconciliation Status"], "completed")
        self.assertEqual(metrics_full["Matched (matched)"], 1)
        self.assertEqual(metrics_full["Amount Mismatch (amount_mismatch)"], 0)
        self.assertEqual(metrics_full["Paid, No Record (paid_no_record)"], 1)
        self.assertEqual(metrics_full["Orphan Payment (orphan_payment)"], 0)
        for rule in IMPLEMENTED_RULES:
            self.assertIn(rule.code, metrics_full)
            self.assertEqual(
                metrics_full[rule.code],
                validation.summary.rule_counts[rule.code],
            )

        # Without reconciliation -> skipped
        bytes_skipped, _ = generate_report(
            validation,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )
        summary_skipped = pd.read_excel(
            io.BytesIO(bytes_skipped),
            sheet_name="summary",
            keep_default_na=False,
        )
        metrics_skipped = dict(zip(summary_skipped["metric"], summary_skipped["value"]))
        self.assertEqual(metrics_skipped["Processing Date"], "2026-12-03")
        self.assertEqual(metrics_skipped["Total Orders"], 2)
        self.assertEqual(metrics_skipped["Reconciliation Status"], "skipped")
        for rule in IMPLEMENTED_RULES:
            self.assertIn(rule.code, metrics_skipped)

    def test_report_filename_format_and_sample_data_end_to_end(self) -> None:
        self.assertEqual(
            format_report_filename(datetime(2026, 12, 3, 9, 5)),
            "orderops_report_20261203_0905.xlsx",
        )
        self.assertRegex(
            format_report_filename(),
            re.compile(r"^orderops_report_\d{8}_\d{4}\.xlsx$"),
        )

        # Sample clean orders + sample payments
        orders_bytes = (SAMPLE_DIR / "sample_orders.csv").read_bytes()
        payments_bytes = (SAMPLE_DIR / "sample_payments.csv").read_bytes()
        orders_load = load_orders(orders_bytes, "sample_orders.csv")
        payments_load = load_payments(payments_bytes, "sample_payments.csv")
        assert orders_load.df is not None and payments_load.df is not None

        clean_val = run_validation(orders_load.df, reference_date=REF_DATE)
        recon_df = reconcile_orders_and_payments(
            clean_val.validated_orders,
            payments_load.df,
        )
        report_bytes, filename = generate_report(
            clean_val,
            reconciliation=recon_df,
            generated_at=GENERATED_AT,
        )
        self.assertEqual(filename, "orderops_report_20261203_0905.xlsx")
        sheets = pd.read_excel(io.BytesIO(report_bytes), sheet_name=None)
        self.assertEqual(list(sheets.keys()), list(REPORT_SHEET_NAMES))
        self.assertEqual(len(sheets["validated_orders"]), len(orders_load.df))
        self.assertEqual(len(sheets["issues_report"]), len(clean_val.issues_report))
        self.assertTrue(
            (sheets["issues_report"]["action"] == REPORT_ISSUE_ACTION).all()
        )
        self.assertEqual(len(sheets["reconciliation"]), len(recon_df))

        # Sample messy orders without payments
        messy_bytes = (SAMPLE_DIR / "sample_orders_messy.csv").read_bytes()
        messy_load = load_orders(messy_bytes, "sample_orders_messy.csv")
        assert messy_load.df is not None
        messy_val = run_validation(messy_load.df, reference_date=REF_DATE)
        messy_report_bytes, _ = generate_report(
            messy_val,
            reconciliation=None,
            generated_at=GENERATED_AT,
        )
        messy_sheets = pd.read_excel(io.BytesIO(messy_report_bytes), sheet_name=None)
        self.assertEqual(list(messy_sheets.keys()), list(REPORT_SHEET_NAMES))
        self.assertEqual(len(messy_sheets["validated_orders"]), len(messy_load.df))
        self.assertEqual(len(messy_sheets["issues_report"]), len(messy_val.issues_report))
        self.assertEqual(
            messy_sheets["reconciliation"].iloc[0, 0],
            RECONCILIATION_SKIPPED_MESSAGE,
        )

    def test_validation_errors_on_invalid_inputs(self) -> None:
        orders_df = _make_orders_df([{"order_id": "ORD-1"}])
        validation = run_validation(orders_df, reference_date=REF_DATE)

        with self.assertRaises(ValueError):
            build_excel_report(
                validation.validated_orders,
                validation.issues_report,
                None,
                None,
            )

        bad_issues = pd.DataFrame({"row_number": [2]})
        with self.assertRaises(ValueError):
            build_excel_report(
                validation.validated_orders,
                bad_issues,
                None,
                validation.summary,
            )

        bad_recon = pd.DataFrame({"order_id": ["ORD-1"]})
        with self.assertRaises(ValueError):
            build_excel_report(
                validation.validated_orders,
                validation.issues_report,
                bad_recon,
                validation.summary,
            )


if __name__ == "__main__":
    unittest.main()
