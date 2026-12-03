"""Order-to-payment DuckDB SQL reconciliation module (Phase 4).

Registers validated orders and payments DataFrames in an in-memory DuckDB
connection and executes readable SQL queries (no pandas merges or joins) to
classify order-to-payment reconciliation findings into four groups:
``matched``, ``amount_mismatch``, ``paid_no_record``, and ``orphan_payment``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

import duckdb
import pandas as pd

RECONCILIATION_TOLERANCE = Decimal("1")

RECONCILIATION_COLUMNS: tuple[str, ...] = (
    "order_id",
    "group",
    "total_amount",
    "payment_amount",
    "difference",
)

RECONCILIATION_GROUPS: tuple[str, ...] = (
    "matched",
    "amount_mismatch",
    "paid_no_record",
    "orphan_payment",
)


@dataclass(frozen=True)
class GroupInfo:
    """Display metadata for a reconciliation finding group."""

    key: str
    label: str
    value_caption: str


RECONCILIATION_GROUP_META: dict[str, GroupInfo] = {
    "matched": GroupInfo(
        key="matched",
        label="Matched",
        value_caption="Matched payment value",
    ),
    "amount_mismatch": GroupInfo(
        key="amount_mismatch",
        label="Amount Mismatch",
        value_caption="Total discrepancy",
    ),
    "paid_no_record": GroupInfo(
        key="paid_no_record",
        label="Paid, No Record",
        value_caption="Unrecorded paid orders",
    ),
    "orphan_payment": GroupInfo(
        key="orphan_payment",
        label="Orphan Payment",
        value_caption="Unmatched payment value",
    ),
}


@dataclass(frozen=True)
class GroupSummary:
    """Aggregated count and Indonesian Rupiah totals for one reconciliation group."""

    group: str
    label: str
    count: int
    total_rupiah: Decimal
    total_order_amount: Decimal
    total_payment_amount: Decimal
    net_difference: Decimal


RECONCILIATION_SQL: str = """
WITH ordered_raw AS (
    SELECT
        ROW_NUMBER() OVER () AS _seq,
        TRIM(CAST(order_id AS VARCHAR)) AS order_id,
        COALESCE(
            TRY_CAST(NULLIF(TRIM(CAST(total_amount AS VARCHAR)), '') AS DECIMAL(18, 4)),
            CAST(0 AS DECIMAL(18, 4))
        ) AS total_amount,
        LOWER(TRIM(CAST(payment_status AS VARCHAR))) AS payment_status
    FROM orders
    WHERE order_id IS NOT NULL
      AND TRIM(CAST(order_id AS VARCHAR)) <> ''
),
deduped_orders AS (
    SELECT
        order_id,
        total_amount,
        payment_status
    FROM (
        SELECT
            order_id,
            total_amount,
            payment_status,
            ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY _seq) AS _rn
        FROM ordered_raw
    )
    WHERE _rn = 1
),
success_payments AS (
    SELECT
        TRIM(CAST(order_id AS VARCHAR)) AS order_id,
        COALESCE(
            SUM(
                TRY_CAST(
                    NULLIF(TRIM(CAST(payment_amount AS VARCHAR)), '') AS DECIMAL(18, 4)
                )
            ),
            CAST(0 AS DECIMAL(18, 4))
        ) AS payment_amount
    FROM payments
    WHERE LOWER(TRIM(CAST(payment_status AS VARCHAR))) = 'success'
      AND order_id IS NOT NULL
      AND TRIM(CAST(order_id AS VARCHAR)) <> ''
    GROUP BY TRIM(CAST(order_id AS VARCHAR))
),
reconciled AS (
    SELECT
        COALESCE(o.order_id, p.order_id) AS order_id,
        CASE
            WHEN o.order_id IS NULL THEN 'orphan_payment'
            WHEN p.order_id IS NULL AND o.payment_status = 'paid' THEN 'paid_no_record'
            WHEN p.order_id IS NOT NULL
                 AND ABS(p.payment_amount - o.total_amount) > 1 THEN 'amount_mismatch'
            WHEN p.order_id IS NOT NULL
                 AND o.payment_status = 'paid'
                 AND ABS(p.payment_amount - o.total_amount) <= 1 THEN 'matched'
            ELSE NULL
        END AS "group",
        CAST(COALESCE(o.total_amount, CAST(0 AS DECIMAL(18, 4))) AS DOUBLE) AS total_amount,
        CAST(COALESCE(p.payment_amount, CAST(0 AS DECIMAL(18, 4))) AS DOUBLE) AS payment_amount,
        CAST(
            COALESCE(p.payment_amount, CAST(0 AS DECIMAL(18, 4)))
            - COALESCE(o.total_amount, CAST(0 AS DECIMAL(18, 4)))
            AS DOUBLE
        ) AS difference
    FROM deduped_orders o
    FULL OUTER JOIN success_payments p
        ON o.order_id = p.order_id
)
SELECT
    order_id,
    "group",
    total_amount,
    payment_amount,
    difference
FROM reconciled
WHERE "group" IS NOT NULL
ORDER BY
    CASE "group"
        WHEN 'matched' THEN 1
        WHEN 'amount_mismatch' THEN 2
        WHEN 'paid_no_record' THEN 3
        WHEN 'orphan_payment' THEN 4
    END,
    order_id
""".strip()

RECONCILIATION_SUMMARY_SQL: str = """
WITH all_groups(group_name, sort_order) AS (
    VALUES
        ('matched', 1),
        ('amount_mismatch', 2),
        ('paid_no_record', 3),
        ('orphan_payment', 4)
)
SELECT
    g.group_name AS "group",
    COUNT(r.order_id)::BIGINT AS order_count,
    COALESCE(SUM(r.total_amount), 0.0) AS total_order_amount,
    COALESCE(SUM(r.payment_amount), 0.0) AS total_payment_amount,
    COALESCE(SUM(r.difference), 0.0) AS net_difference,
    CASE g.group_name
        WHEN 'matched' THEN COALESCE(SUM(r.payment_amount), 0.0)
        WHEN 'amount_mismatch' THEN COALESCE(SUM(ABS(r.difference)), 0.0)
        WHEN 'paid_no_record' THEN COALESCE(SUM(r.total_amount), 0.0)
        WHEN 'orphan_payment' THEN COALESCE(SUM(r.payment_amount), 0.0)
    END AS total_rupiah
FROM all_groups g
LEFT JOIN reconciliation r
    ON r."group" = g.group_name
GROUP BY g.group_name, g.sort_order
ORDER BY g.sort_order
""".strip()

_REQUIRED_ORDER_RECON_COLUMNS: tuple[str, ...] = (
    "order_id",
    "total_amount",
    "payment_status",
)
_REQUIRED_PAYMENT_RECON_COLUMNS: tuple[str, ...] = (
    "order_id",
    "payment_amount",
)


def _to_decimal(value: object) -> Decimal:
    """Convert a numeric SQL aggregate to Decimal without negative zero."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return Decimal("0")
    dec = Decimal(str(value))
    if dec == 0:
        return Decimal("0")
    if dec == dec.to_integral_value():
        return dec.quantize(Decimal("1"))
    return dec.normalize()


def _validate_columns(
    df: pd.DataFrame,
    required: Sequence[str],
    table_label: str,
) -> None:
    """Raise ValueError if any required column is missing from df."""
    missing = [col for col in required if col not in df.columns]
    if missing:
        cols_str = ", ".join(missing)
        raise ValueError(f"{table_label} is missing required column(s): {cols_str}")


def reconcile_orders_and_payments(
    orders_df: pd.DataFrame,
    payments_df: pd.DataFrame,
) -> pd.DataFrame:
    """Reconcile validated orders against payments using DuckDB SQL queries.

    Only payments with ``payment_status = 'success'`` (case-insensitive) count as
    money in. Returns one row per finding across ``matched``,
    ``amount_mismatch``, ``paid_no_record``, and ``orphan_payment``.
    """
    _validate_columns(orders_df, _REQUIRED_ORDER_RECON_COLUMNS, "orders_df")
    _validate_columns(payments_df, _REQUIRED_PAYMENT_RECON_COLUMNS, "payments_df")

    orders_view = pd.DataFrame(
        {
            "order_id": orders_df["order_id"].tolist(),
            "total_amount": orders_df["total_amount"].tolist(),
            "payment_status": orders_df["payment_status"].tolist(),
        }
    )
    payment_statuses = (
        payments_df["payment_status"].tolist()
        if "payment_status" in payments_df.columns
        else [""] * len(payments_df)
    )
    payments_view = pd.DataFrame(
        {
            "order_id": payments_df["order_id"].tolist(),
            "payment_amount": payments_df["payment_amount"].tolist(),
            "payment_status": payment_statuses,
        }
    )

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        con.register("payments", payments_view)
        result_df = con.execute(RECONCILIATION_SQL).df()

    return result_df.loc[:, list(RECONCILIATION_COLUMNS)].copy()


def summarize_reconciliation(reconciliation_df: pd.DataFrame) -> dict[str, GroupSummary]:
    """Summarize counts and Rupiah totals per reconciliation group via DuckDB SQL."""
    _validate_columns(reconciliation_df, RECONCILIATION_COLUMNS, "reconciliation_df")

    recon_view = pd.DataFrame(
        {
            "order_id": reconciliation_df["order_id"].tolist(),
            "group": reconciliation_df["group"].tolist(),
            "total_amount": reconciliation_df["total_amount"].tolist(),
            "payment_amount": reconciliation_df["payment_amount"].tolist(),
            "difference": reconciliation_df["difference"].tolist(),
        }
    )

    with duckdb.connect(":memory:") as con:
        con.register("reconciliation", recon_view)
        summary_df = con.execute(RECONCILIATION_SUMMARY_SQL).df()

    summaries: dict[str, GroupSummary] = {}
    for row in summary_df.itertuples(index=False):
        group_key = str(row.group)
        meta = RECONCILIATION_GROUP_META[group_key]
        summaries[group_key] = GroupSummary(
            group=group_key,
            label=meta.label,
            count=int(row.order_count),
            total_rupiah=_to_decimal(row.total_rupiah),
            total_order_amount=_to_decimal(row.total_order_amount),
            total_payment_amount=_to_decimal(row.total_payment_amount),
            net_difference=_to_decimal(row.net_difference),
        )
    return summaries


def filter_reconciliation(
    reconciliation_df: pd.DataFrame,
    *,
    groups: Sequence[str] = (),
) -> pd.DataFrame:
    """Filter a reconciliation DataFrame by finding group(s) for UI display."""
    _validate_columns(reconciliation_df, RECONCILIATION_COLUMNS, "reconciliation_df")
    if not groups:
        return reconciliation_df.copy()
    group_set = set(groups)
    mask = reconciliation_df["group"].isin(group_set)
    return reconciliation_df.loc[mask].reset_index(drop=True)
