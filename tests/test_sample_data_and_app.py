"""Unit and UI tests for Phase 7 (sample-data generator, datasets, and Streamlit app)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from generate_sample_data import DEFAULT_SEED, write_sample_data
from ops.loader import (
    REQUIRED_ORDER_COLUMNS,
    REQUIRED_PAYMENT_COLUMNS,
    load_orders,
    load_payments,
)
from ops.reconcile import reconcile_orders_and_payments, summarize_reconciliation
from ops.validator import run_validation
import app as orderops_app

ROOT_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT_DIR / "sample_data"
APP_PATH = ROOT_DIR / "app.py"
REF_DATE = date(2026, 12, 1)


class TestSampleDataGeneratorAndDatasets(unittest.TestCase):
    """Verify deterministic sample generation, planted issues, and reconciliation counts."""

    def test_generator_is_deterministic_and_matches_committed_sample_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            orders_a, payments_a = write_sample_data(Path(tmp_a), seed=DEFAULT_SEED)
            orders_b, payments_b = write_sample_data(Path(tmp_b), seed=DEFAULT_SEED)

            self.assertEqual(orders_a.read_bytes(), orders_b.read_bytes())
            self.assertEqual(payments_a.read_bytes(), payments_b.read_bytes())
            self.assertEqual(
                orders_a.read_bytes(),
                (SAMPLE_DIR / "sample_orders.csv").read_bytes(),
            )
            self.assertEqual(
                payments_a.read_bytes(),
                (SAMPLE_DIR / "sample_payments.csv").read_bytes(),
            )

    def test_sample_orders_has_1000_rows_and_planted_problem_counts(self) -> None:
        orders_bytes = (SAMPLE_DIR / "sample_orders.csv").read_bytes()
        loaded = load_orders(orders_bytes, "sample_orders.csv")
        self.assertTrue(loaded.is_valid)
        assert loaded.df is not None

        for col in REQUIRED_ORDER_COLUMNS:
            self.assertIn(col, loaded.columns)
        self.assertEqual(loaded.row_count, 1000)

        res_ref = run_validation(loaded.df, reference_date=REF_DATE)
        res_today = run_validation(loaded.df)
        self.assertEqual(res_ref.summary, res_today.summary)

        summary = res_ref.summary
        self.assertEqual(summary.total_orders, 1000)
        self.assertEqual(summary.clean_orders, 806)
        self.assertEqual(summary.flagged_orders, 194)
        self.assertEqual(
            summary.rule_counts,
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

        # Ensure R06 includes landline detections and R07 covers all 5 conflict categories.
        r06_messages = [i.message for i in res_ref.issues if i.rule_code == "R06"]
        self.assertTrue(any("landline" in msg.lower() for msg in r06_messages))

        r07_messages = " ".join(i.message for i in res_ref.issues if i.rule_code == "R07")
        for keyword in ("Cancelled", "Delivered", "Returned", "Shipped", "refunded"):
            self.assertIn(keyword, r07_messages)

    def test_sample_payments_statuses_and_reconciliation_groups(self) -> None:
        orders_loaded = load_orders(
            (SAMPLE_DIR / "sample_orders.csv").read_bytes(),
            "sample_orders.csv",
        )
        payments_loaded = load_payments(
            (SAMPLE_DIR / "sample_payments.csv").read_bytes(),
            "sample_payments.csv",
        )
        self.assertTrue(orders_loaded.is_valid)
        self.assertTrue(payments_loaded.is_valid)
        assert orders_loaded.df is not None and payments_loaded.df is not None

        for col in REQUIRED_PAYMENT_COLUMNS:
            self.assertIn(col, payments_loaded.columns)
        self.assertEqual(payments_loaded.row_count, 920)

        statuses = set(payments_loaded.df["payment_status"].tolist())
        self.assertEqual(statuses, {"success", "pending", "failed"})

        validated = run_validation(orders_loaded.df, reference_date=REF_DATE)
        recon_df = reconcile_orders_and_payments(
            validated.validated_orders,
            payments_loaded.df,
        )
        recon_summary = summarize_reconciliation(recon_df)

        self.assertEqual(recon_summary["matched"].count, 748)
        self.assertEqual(recon_summary["matched"].total_rupiah, Decimal("270895000"))
        self.assertEqual(recon_summary["amount_mismatch"].count, 20)
        self.assertEqual(recon_summary["amount_mismatch"].total_rupiah, Decimal("235000"))
        self.assertEqual(recon_summary["paid_no_record"].count, 30)
        self.assertEqual(recon_summary["paid_no_record"].total_rupiah, Decimal("8235000"))
        self.assertEqual(recon_summary["orphan_payment"].count, 15)
        self.assertEqual(recon_summary["orphan_payment"].total_rupiah, Decimal("2903000"))


class TestStreamlitAppSampleButtonsAndErrors(unittest.TestCase):
    """Verify Streamlit sample buttons, sections, and friendly error handling."""

    def test_try_with_sample_data_orders_only_and_with_payments(self) -> None:
        at = AppTest.from_file(str(APP_PATH), default_timeout=20)
        at.run()
        self.assertFalse(at.exception)

        button_labels = [btn.label for btn in at.button]
        self.assertIn("Try with sample data", button_labels)
        self.assertIn("Try with sample data + payments", button_labels)

        # Click "Try with sample data" (orders only)
        orders_btn = next(b for b in at.button if b.label == "Try with sample data")
        orders_btn.click().run()
        self.assertFalse(at.exception)

        headers_orders_only = [h.value for h in at.header]
        self.assertIn("Validation Dashboard", headers_orders_only)
        self.assertIn("Operational Insights", headers_orders_only)
        self.assertIn("Export Report", headers_orders_only)
        self.assertNotIn("Payment Reconciliation", headers_orders_only)

        # Click "Try with sample data + payments"
        both_btn = next(
            b for b in at.button if b.label == "Try with sample data + payments"
        )
        both_btn.click().run()
        self.assertFalse(at.exception)

        headers_with_payments = [h.value for h in at.header]
        self.assertIn("Validation Dashboard", headers_with_payments)
        self.assertIn("Operational Insights", headers_with_payments)
        self.assertIn("Payment Reconciliation", headers_with_payments)
        self.assertIn("Export Report", headers_with_payments)

    def test_missing_sample_file_shows_friendly_error_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as empty_dir:
            with patch.object(orderops_app, "SAMPLE_DATA_DIR", Path(empty_dir)):
                data, err = orderops_app._read_sample_file("sample_orders.csv")
                self.assertIsNone(data)
                self.assertIsNotNone(err)
                assert err is not None
                self.assertIn("could not be loaded", err)
                self.assertNotIn("Traceback", err)

        at = AppTest.from_file(str(APP_PATH), default_timeout=20)
        at.run()
        with patch("pathlib.Path.read_bytes", side_effect=OSError("missing sample file")):
            btn = next(b for b in at.button if b.label == "Try with sample data")
            btn.click().run()

        self.assertFalse(at.exception)
        self.assertGreater(len(at.error), 0)
        error_text = at.error[0].value
        self.assertIn("could not be loaded", error_text)
        self.assertNotIn("Traceback", error_text)


if __name__ == "__main__":
    unittest.main()
