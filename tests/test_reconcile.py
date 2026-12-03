"""Unit tests for OrderOps Phase 4 (DuckDB SQL order-to-payment reconciliation)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest

import pandas as pd

from ops.reconcile import (
    RECONCILIATION_COLUMNS,
    RECONCILIATION_GROUPS,
    filter_reconciliation,
    reconcile_orders_and_payments,
    summarize_reconciliation,
)
from ops.validator import run_validation

REF_DATE = date(2026, 12, 1)


def _make_orders_df(rows: list[dict[str, str]]) -> pd.DataFrame:
    columns = [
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
    ]
    full_rows: list[dict[str, str]] = []
    for idx, row in enumerate(rows, start=1):
        base = {
            "order_id": f"ORD-{idx}",
            "order_date": "2026-11-10",
            "customer_name": f"Customer {idx}",
            "customer_phone": f"08120000{idx:04d}",
            "customer_email": f"c{idx}@example.id",
            "product_name": f"Product {idx}",
            "quantity": "1",
            "unit_price": row.get("total_amount", "100000"),
            "discount_amount": "0",
            "shipping_cost": "0",
            "total_amount": "100000",
            "channel": "tokopedia",
            "order_status": "delivered",
            "payment_status": "paid",
        }
        base.update(row)
        full_rows.append(base)
    df = pd.DataFrame(full_rows, columns=columns, dtype=str)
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
            "payment_id": f"PAY-{idx}",
            "order_id": f"ORD-{idx}",
            "payment_date": "2026-11-10",
            "payment_amount": "100000",
            "payment_method": "QRIS",
            "payment_status": "success",
        }
        base.update(row)
        full_rows.append(base)
    df = pd.DataFrame(full_rows, columns=columns, dtype=str)
    df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df


class TestReconcileOrdersAndPayments(unittest.TestCase):
    """Unit tests covering all 4 reconciliation groups and SQL edge cases."""

    def test_all_four_groups_with_tiny_handmade_dataset(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-1", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-2", "total_amount": "200000", "payment_status": "paid"},
                {"order_id": "ORD-3", "total_amount": "150000", "payment_status": "paid"},
                {"order_id": "ORD-4", "total_amount": "75000", "payment_status": "unpaid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {
                    "payment_id": "PAY-1",
                    "order_id": "ORD-1",
                    "payment_amount": "100000",
                    "payment_status": "success",
                },
                {
                    "payment_id": "PAY-2",
                    "order_id": "ORD-2",
                    "payment_amount": "180000",
                    "payment_status": "success",
                },
                {
                    "payment_id": "PAY-3",
                    "order_id": "ORD-3",
                    "payment_amount": "150000",
                    "payment_status": "pending",
                },
                {
                    "payment_id": "PAY-4",
                    "order_id": "ORD-3",
                    "payment_amount": "150000",
                    "payment_status": "failed",
                },
                {
                    "payment_id": "PAY-5",
                    "order_id": "ORD-999",
                    "payment_amount": "90000",
                    "payment_status": "success",
                },
                {
                    "payment_id": "PAY-6",
                    "order_id": "ORD-998",
                    "payment_amount": "50000",
                    "payment_status": "failed",
                },
            ]
        )

        validated_orders = run_validation(orders_df, reference_date=REF_DATE).validated_orders
        recon_df = reconcile_orders_and_payments(validated_orders, payments_df)

        self.assertEqual(tuple(recon_df.columns), RECONCILIATION_COLUMNS)
        expected_rows = [
            {
                "order_id": "ORD-1",
                "group": "matched",
                "total_amount": 100000.0,
                "payment_amount": 100000.0,
                "difference": 0.0,
            },
            {
                "order_id": "ORD-2",
                "group": "amount_mismatch",
                "total_amount": 200000.0,
                "payment_amount": 180000.0,
                "difference": -20000.0,
            },
            {
                "order_id": "ORD-3",
                "group": "paid_no_record",
                "total_amount": 150000.0,
                "payment_amount": 0.0,
                "difference": -150000.0,
            },
            {
                "order_id": "ORD-999",
                "group": "orphan_payment",
                "total_amount": 0.0,
                "payment_amount": 90000.0,
                "difference": 90000.0,
            },
        ]
        self.assertEqual(recon_df.to_dict(orient="records"), expected_rows)

        summary = summarize_reconciliation(recon_df)
        self.assertEqual(tuple(summary.keys()), RECONCILIATION_GROUPS)
        self.assertEqual(summary["matched"].count, 1)
        self.assertEqual(summary["matched"].total_rupiah, Decimal("100000"))
        self.assertEqual(summary["amount_mismatch"].count, 1)
        self.assertEqual(summary["amount_mismatch"].total_rupiah, Decimal("20000"))
        self.assertEqual(summary["paid_no_record"].count, 1)
        self.assertEqual(summary["paid_no_record"].total_rupiah, Decimal("150000"))
        self.assertEqual(summary["orphan_payment"].count, 1)
        self.assertEqual(summary["orphan_payment"].total_rupiah, Decimal("90000"))

    def test_tolerance_boundary_at_one_rupiah(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-PLUS1", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-MINUS1", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-OVER", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-UNDER", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-PLUS2", "total_amount": "100000", "payment_status": "paid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "P1", "order_id": "ORD-PLUS1", "payment_amount": "100001"},
                {"payment_id": "P2", "order_id": "ORD-MINUS1", "payment_amount": "99999"},
                {"payment_id": "P3", "order_id": "ORD-OVER", "payment_amount": "100001.01"},
                {"payment_id": "P4", "order_id": "ORD-UNDER", "payment_amount": "99998.99"},
                {"payment_id": "P5", "order_id": "ORD-PLUS2", "payment_amount": "100002"},
            ]
        )

        recon_df = reconcile_orders_and_payments(orders_df, payments_df)
        by_order = recon_df.set_index("order_id")["group"].to_dict()

        self.assertEqual(by_order["ORD-PLUS1"], "matched")
        self.assertEqual(by_order["ORD-MINUS1"], "matched")
        self.assertEqual(by_order["ORD-OVER"], "amount_mismatch")
        self.assertEqual(by_order["ORD-UNDER"], "amount_mismatch")
        self.assertEqual(by_order["ORD-PLUS2"], "amount_mismatch")

    def test_multiple_success_payments_summed_and_non_success_ignored(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-SPLIT", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-DOUBLE", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-UNPAID-PAID", "total_amount": "50000", "payment_status": "unpaid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "P1", "order_id": "ORD-SPLIT", "payment_amount": "60000", "payment_status": "SUCCESS"},
                {"payment_id": "P2", "order_id": "ORD-SPLIT", "payment_amount": "40000", "payment_status": "success"},
                {"payment_id": "P3", "order_id": "ORD-SPLIT", "payment_amount": "99999", "payment_status": "pending"},
                {"payment_id": "P4", "order_id": "ORD-DOUBLE", "payment_amount": "100000", "payment_status": "success"},
                {"payment_id": "P5", "order_id": "ORD-DOUBLE", "payment_amount": "100000", "payment_status": "success"},
                {"payment_id": "P6", "order_id": "ORD-UNPAID-PAID", "payment_amount": "80000", "payment_status": "success"},
            ]
        )

        recon_df = reconcile_orders_and_payments(orders_df, payments_df)
        rows = {r["order_id"]: r for r in recon_df.to_dict(orient="records")}

        self.assertEqual(rows["ORD-SPLIT"]["group"], "matched")
        self.assertEqual(rows["ORD-SPLIT"]["payment_amount"], 100000.0)
        self.assertEqual(rows["ORD-SPLIT"]["difference"], 0.0)

        self.assertEqual(rows["ORD-DOUBLE"]["group"], "amount_mismatch")
        self.assertEqual(rows["ORD-DOUBLE"]["payment_amount"], 200000.0)
        self.assertEqual(rows["ORD-DOUBLE"]["difference"], 100000.0)

        self.assertEqual(rows["ORD-UNPAID-PAID"]["group"], "amount_mismatch")
        self.assertEqual(rows["ORD-UNPAID-PAID"]["difference"], 30000.0)

    def test_validated_orders_integration_dedup_and_immutability(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-DUP", "total_amount": "120000", "payment_status": "paid"},
                {"order_id": "ORD-DUP", "total_amount": "120000", "payment_status": "paid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "P1", "order_id": "ORD-DUP", "payment_amount": "120000", "payment_status": "success"},
            ]
        )

        validated_orders = run_validation(orders_df, reference_date=REF_DATE).validated_orders
        orders_snapshot = validated_orders.copy(deep=True)
        payments_snapshot = payments_df.copy(deep=True)

        recon_df = reconcile_orders_and_payments(validated_orders, payments_df)

        self.assertEqual(len(recon_df), 1)
        self.assertEqual(recon_df.iloc[0]["order_id"], "ORD-DUP")
        self.assertEqual(recon_df.iloc[0]["group"], "matched")
        pd.testing.assert_frame_equal(validated_orders, orders_snapshot)
        pd.testing.assert_frame_equal(payments_df, payments_snapshot)

    def test_empty_inputs_missing_optional_status_and_validation_errors(self) -> None:
        empty_orders = _make_orders_df([])
        empty_payments = _make_payments_df([])

        empty_recon = reconcile_orders_and_payments(empty_orders, empty_payments)
        self.assertTrue(empty_recon.empty)
        self.assertEqual(tuple(empty_recon.columns), RECONCILIATION_COLUMNS)

        empty_summary = summarize_reconciliation(empty_recon)
        self.assertEqual(tuple(empty_summary.keys()), RECONCILIATION_GROUPS)
        for group_key in RECONCILIATION_GROUPS:
            self.assertEqual(empty_summary[group_key].count, 0)
            self.assertEqual(empty_summary[group_key].total_rupiah, Decimal("0"))

        orders_one = _make_orders_df(
            [{"order_id": "ORD-1", "total_amount": "100000", "payment_status": "paid"}]
        )
        payments_no_status = _make_payments_df(
            [{"payment_id": "P1", "order_id": "ORD-1", "payment_amount": "100000"}]
        ).drop(columns=["payment_status"])
        recon_no_status = reconcile_orders_and_payments(orders_one, payments_no_status)
        self.assertEqual(len(recon_no_status), 1)
        self.assertEqual(recon_no_status.iloc[0]["group"], "paid_no_record")

        with self.assertRaises(ValueError):
            reconcile_orders_and_payments(pd.DataFrame({"order_id": ["ORD-1"]}), empty_payments)
        with self.assertRaises(ValueError):
            reconcile_orders_and_payments(orders_one, pd.DataFrame({"order_id": ["ORD-1"]}))

    def test_filter_reconciliation_groups(self) -> None:
        orders_df = _make_orders_df(
            [
                {"order_id": "ORD-1", "total_amount": "100000", "payment_status": "paid"},
                {"order_id": "ORD-2", "total_amount": "200000", "payment_status": "paid"},
            ]
        )
        payments_df = _make_payments_df(
            [
                {"payment_id": "P1", "order_id": "ORD-1", "payment_amount": "100000", "payment_status": "success"},
            ]
        )

        recon_df = reconcile_orders_and_payments(orders_df, payments_df)
        self.assertEqual(len(filter_reconciliation(recon_df)), 2)

        only_missing = filter_reconciliation(recon_df, groups=["paid_no_record"])
        self.assertEqual(len(only_missing), 1)
        self.assertEqual(only_missing.iloc[0]["order_id"], "ORD-2")


if __name__ == "__main__":
    unittest.main()
