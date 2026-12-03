"""Unit tests for OrderOps Phase 5 (DuckDB SQL operational insights)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
import unittest

import pandas as pd

from ops.insights import (
    FLAGGED_PCT_BY_CHANNEL_COLUMNS,
    INSIGHT_KEYS,
    ORDER_COUNT_BY_STATUS_COLUMNS,
    REVENUE_BY_CHANNEL_COLUMNS,
    REVENUE_BY_DAY_COLUMNS,
    TOP_PRODUCTS_BY_REVENUE_COLUMNS,
    compute_insights,
    query_flagged_pct_by_channel,
    query_order_count_by_status,
    query_revenue_by_channel,
    query_revenue_by_day,
    query_top_products_by_revenue,
    summarize_insights,
)
from ops.loader import load_orders
from ops.validator import run_validation

REF_DATE = date(2026, 12, 1)
SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


def _make_validated_orders_df(rows: list[dict[str, str]]) -> pd.DataFrame:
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
        "order_date_clean",
        "expected_total",
        "validation_status",
        "issue_count",
        "issues_summary",
    ]
    full_rows: list[dict[str, str]] = []
    for idx, row in enumerate(rows, start=1):
        total = row.get("total_amount", "100000")
        order_date = row.get("order_date", "2026-11-10")
        base = {
            "order_id": f"ORD-{idx}",
            "order_date": order_date,
            "customer_name": f"Customer {idx}",
            "customer_phone": f"08120000{idx:04d}",
            "customer_email": f"c{idx}@example.id",
            "product_name": f"Product {idx}",
            "quantity": "1",
            "unit_price": total,
            "discount_amount": "0",
            "shipping_cost": "0",
            "total_amount": total,
            "channel": "tokopedia",
            "order_status": "delivered",
            "payment_status": "paid",
            "order_date_clean": row.get("order_date_clean", order_date),
            "expected_total": total,
            "validation_status": "valid",
            "issue_count": "0",
            "issues_summary": "",
        }
        base.update(row)
        full_rows.append(base)
    df = pd.DataFrame(full_rows, columns=columns, dtype=str)
    df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df


class TestOperationalInsights(unittest.TestCase):
    """Unit tests covering Phase 5 DuckDB SQL insight queries and summaries."""

    def test_revenue_by_channel_excludes_cancelled_and_sums_accurately(self) -> None:
        orders_df = _make_validated_orders_df(
            [
                {
                    "order_id": "ORD-1",
                    "channel": "tokopedia",
                    "order_status": "delivered",
                    "total_amount": "150000",
                },
                {
                    "order_id": "ORD-2",
                    "channel": "Tokopedia",
                    "order_status": "shipped",
                    "total_amount": "250000",
                },
                {
                    "order_id": "ORD-3",
                    "channel": "tokopedia",
                    "order_status": "cancelled",
                    "total_amount": "999000",
                },
                {
                    "order_id": "ORD-4",
                    "channel": "shopee",
                    "order_status": "confirmed",
                    "total_amount": "300000",
                },
                {
                    "order_id": "ORD-5",
                    "channel": "shopee",
                    "order_status": "Cancelled",
                    "total_amount": "120000",
                },
                {
                    "order_id": "ORD-6",
                    "channel": "whatsapp",
                    "order_status": "cancelled",
                    "total_amount": "500000",
                },
            ]
        )

        result_df = query_revenue_by_channel(orders_df)

        self.assertEqual(tuple(result_df.columns), REVENUE_BY_CHANNEL_COLUMNS)
        self.assertEqual(
            result_df.to_dict(orient="records"),
            [
                {"channel": "tokopedia", "revenue": 400000.0, "order_count": 2},
                {"channel": "shopee", "revenue": 300000.0, "order_count": 1},
            ],
        )

    def test_flagged_pct_per_channel_exact_percentages(self) -> None:
        # Build raw order rows with known validation outcomes via run_validation:
        # - shopee: 2 orders, 1 flagged (R07 cancelled+paid), 1 valid -> 50.0%
        # - tiktok_shop: 3 orders, 1 flagged (R06 landline), 2 valid -> 33.33%
        # - tokopedia: 2 orders, 0 flagged -> 0.0%
        # - whatsapp: 1 order, 1 flagged (R03 qty=0) -> 100.0%
        raw_df = _make_validated_orders_df(
            [
                {
                    "order_id": "ORD-1",
                    "channel": "whatsapp",
                    "quantity": "0",
                    "unit_price": "100000",
                    "total_amount": "0",
                    "order_status": "pending",
                    "payment_status": "unpaid",
                },
                {
                    "order_id": "ORD-2",
                    "channel": "shopee",
                    "order_status": "cancelled",
                    "payment_status": "paid",
                    "total_amount": "150000",
                },
                {
                    "order_id": "ORD-3",
                    "channel": "shopee",
                    "order_status": "delivered",
                    "payment_status": "paid",
                    "total_amount": "200000",
                },
                {
                    "order_id": "ORD-4",
                    "channel": "tiktok_shop",
                    "customer_phone": "0215551234",
                    "total_amount": "100000",
                },
                {
                    "order_id": "ORD-5",
                    "channel": "tiktok_shop",
                    "total_amount": "120000",
                },
                {
                    "order_id": "ORD-6",
                    "channel": "tiktok_shop",
                    "total_amount": "130000",
                },
                {
                    "order_id": "ORD-7",
                    "channel": "tokopedia",
                    "total_amount": "180000",
                },
                {
                    "order_id": "ORD-8",
                    "channel": "tokopedia",
                    "total_amount": "220000",
                },
            ]
        ).drop(
            columns=[
                "order_date_clean",
                "expected_total",
                "validation_status",
                "issue_count",
                "issues_summary",
            ]
        )

        validated_df = run_validation(raw_df, reference_date=REF_DATE).validated_orders
        result_df = query_flagged_pct_by_channel(validated_df)

        self.assertEqual(tuple(result_df.columns), FLAGGED_PCT_BY_CHANNEL_COLUMNS)
        self.assertEqual(
            result_df.to_dict(orient="records"),
            [
                {
                    "channel": "whatsapp",
                    "flagged_orders": 1,
                    "total_orders": 1,
                    "flagged_pct": 100.0,
                },
                {
                    "channel": "shopee",
                    "flagged_orders": 1,
                    "total_orders": 2,
                    "flagged_pct": 50.0,
                },
                {
                    "channel": "tiktok_shop",
                    "flagged_orders": 1,
                    "total_orders": 3,
                    "flagged_pct": 33.33,
                },
                {
                    "channel": "tokopedia",
                    "flagged_orders": 0,
                    "total_orders": 2,
                    "flagged_pct": 0.0,
                },
            ],
        )

    def test_order_count_by_status(self) -> None:
        orders_df = _make_validated_orders_df(
            [
                {"order_status": "delivered"},
                {"order_status": "Delivered"},
                {"order_status": "delivered"},
                {"order_status": "cancelled"},
                {"order_status": "pending"},
                {"order_status": ""},
            ]
        )

        result_df = query_order_count_by_status(orders_df)

        self.assertEqual(tuple(result_df.columns), ORDER_COUNT_BY_STATUS_COLUMNS)
        self.assertEqual(
            result_df.to_dict(orient="records"),
            [
                {"order_status": "delivered", "order_count": 3},
                {"order_status": "(unknown)", "order_count": 1},
                {"order_status": "cancelled", "order_count": 1},
                {"order_status": "pending", "order_count": 1},
            ],
        )

    def test_revenue_by_day_uses_order_date_clean_and_skips_invalid_dates(self) -> None:
        orders_df = _make_validated_orders_df(
            [
                {
                    "order_date": "12/01/2025",
                    "order_date_clean": "2025-01-12",
                    "total_amount": "100000",
                    "order_status": "delivered",
                },
                {
                    "order_date": "12 Jan 2025",
                    "order_date_clean": "2025-01-12",
                    "total_amount": "50000",
                    "order_status": "shipped",
                },
                {
                    "order_date": "2025-01-10",
                    "order_date_clean": "2025-01-10",
                    "total_amount": "200000",
                    "order_status": "delivered",
                },
                {
                    "order_date": "2025-01-11",
                    "order_date_clean": "2025-01-11",
                    "total_amount": "750000",
                    "order_status": "cancelled",
                },
                {
                    "order_date": "31/02/2025",
                    "order_date_clean": "31/02/2025",
                    "total_amount": "90000",
                    "order_status": "delivered",
                },
                {
                    "order_date": "",
                    "order_date_clean": "",
                    "total_amount": "80000",
                    "order_status": "delivered",
                },
            ]
        )

        result_df = query_revenue_by_day(orders_df)

        self.assertEqual(tuple(result_df.columns), REVENUE_BY_DAY_COLUMNS)
        records = [
            {
                "order_date_clean": pd.Timestamp(row["order_date_clean"]).date(),
                "revenue": row["revenue"],
                "order_count": row["order_count"],
            }
            for row in result_df.to_dict(orient="records")
        ]
        self.assertEqual(
            records,
            [
                {
                    "order_date_clean": date(2025, 1, 10),
                    "revenue": 200000.0,
                    "order_count": 1,
                },
                {
                    "order_date_clean": date(2025, 1, 12),
                    "revenue": 150000.0,
                    "order_count": 2,
                },
            ],
        )

    def test_top_10_products_by_revenue_caps_at_ten_and_excludes_cancelled(self) -> None:
        rows: list[dict[str, str]] = []
        for idx in range(1, 13):
            rows.append(
                {
                    "order_id": f"ORD-{idx}",
                    "product_name": f"Produk {idx:02d}",
                    "total_amount": str(idx * 10000),
                    "order_status": "delivered",
                }
            )
        rows.append(
            {
                "order_id": "ORD-CANCEL",
                "product_name": "Produk 01",
                "total_amount": "9000000",
                "order_status": "cancelled",
            }
        )
        orders_df = _make_validated_orders_df(rows)

        result_df = query_top_products_by_revenue(orders_df)

        self.assertEqual(tuple(result_df.columns), TOP_PRODUCTS_BY_REVENUE_COLUMNS)
        self.assertEqual(len(result_df), 10)
        self.assertEqual(result_df.iloc[0]["product_name"], "Produk 12")
        self.assertEqual(result_df.iloc[0]["revenue"], 120000.0)
        self.assertEqual(result_df.iloc[9]["product_name"], "Produk 03")
        self.assertEqual(result_df.iloc[9]["revenue"], 30000.0)
        self.assertNotIn("Produk 01", result_df["product_name"].tolist())
        self.assertNotIn("Produk 02", result_df["product_name"].tolist())

    def test_compute_insights_and_summarize_on_sample_data_and_immutability(self) -> None:
        load_res = load_orders(
            (SAMPLE_DIR / "sample_orders.csv").read_bytes(),
            "sample_orders.csv",
        )
        self.assertTrue(load_res.is_valid)
        assert load_res.df is not None

        validated_df = run_validation(
            load_res.df,
            reference_date=REF_DATE,
        ).validated_orders
        snapshot = validated_df.copy(deep=True)

        insights = compute_insights(validated_df)
        summary = summarize_insights(validated_df)

        self.assertEqual(tuple(insights.keys()), INSIGHT_KEYS)
        pd.testing.assert_frame_equal(validated_df, snapshot)

        # sample_orders.csv has 1,000 rows (940 non-cancelled, 60 cancelled)
        # generated deterministically with seed=42.
        self.assertEqual(summary.non_cancelled_orders, 940)
        self.assertEqual(summary.cancelled_orders, 60)
        self.assertEqual(summary.total_revenue, Decimal("328860000"))
        self.assertEqual(summary.active_days, 98)
        self.assertEqual(summary.unparseable_date_orders, 11)
        self.assertEqual(summary.top_channel, "shopee")
        self.assertEqual(summary.top_channel_revenue, Decimal("110481000"))

        messy_res = load_orders(
            (SAMPLE_DIR / "sample_orders_messy.csv").read_bytes(),
            "sample_orders_messy.csv",
        )
        self.assertTrue(messy_res.is_valid)
        assert messy_res.df is not None
        messy_validated = run_validation(
            messy_res.df,
            reference_date=REF_DATE,
        ).validated_orders
        messy_summary = summarize_insights(messy_validated)
        self.assertEqual(messy_summary.unparseable_date_orders, 1)

    def test_empty_inputs_and_missing_column_validation_errors(self) -> None:
        empty_df = _make_validated_orders_df([])

        insights = compute_insights(empty_df)
        self.assertEqual(tuple(insights.keys()), INSIGHT_KEYS)
        for key in INSIGHT_KEYS:
            self.assertTrue(insights[key].empty)

        summary = summarize_insights(empty_df)
        self.assertEqual(summary.total_revenue, Decimal("0"))
        self.assertEqual(summary.non_cancelled_orders, 0)
        self.assertEqual(summary.cancelled_orders, 0)
        self.assertEqual(summary.active_days, 0)
        self.assertEqual(summary.avg_daily_revenue, Decimal("0"))
        self.assertIsNone(summary.top_channel)
        self.assertIsNone(summary.top_product)
        self.assertIsNone(summary.highest_flagged_channel)
        self.assertEqual(summary.highest_flagged_pct, 0.0)

        with self.assertRaises(ValueError):
            query_revenue_by_channel(pd.DataFrame({"channel": ["shopee"]}))
        with self.assertRaises(ValueError):
            query_order_count_by_status(pd.DataFrame({"channel": ["shopee"]}))
        with self.assertRaises(ValueError):
            query_revenue_by_day(pd.DataFrame({"order_status": ["delivered"]}))
        with self.assertRaises(ValueError):
            query_top_products_by_revenue(pd.DataFrame({"product_name": ["A"]}))
        with self.assertRaises(ValueError):
            query_top_products_by_revenue(empty_df, limit=0)
        with self.assertRaises(ValueError):
            query_flagged_pct_by_channel(pd.DataFrame({"channel": ["shopee"]}))
        with self.assertRaises(ValueError):
            compute_insights(pd.DataFrame({"channel": ["shopee"]}))


if __name__ == "__main__":
    unittest.main()
