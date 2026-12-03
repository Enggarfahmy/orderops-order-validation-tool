"""Operational insights DuckDB SQL aggregation module (Phase 5).

Registers validated orders in an in-memory DuckDB connection and executes
readable SQL queries (no pandas groupby/merge aggregations) for:
- revenue by channel (excluding cancelled orders)
- order count by order_status
- revenue by day using order_date_clean (excluding cancelled orders)
- top 10 products by revenue (excluding cancelled orders)
- flagged % per channel (flagged orders / total orders per channel)
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

import duckdb
import pandas as pd

REVENUE_BY_CHANNEL_COLUMNS: tuple[str, ...] = ("channel", "revenue", "order_count")
ORDER_COUNT_BY_STATUS_COLUMNS: tuple[str, ...] = ("order_status", "order_count")
REVENUE_BY_DAY_COLUMNS: tuple[str, ...] = ("order_date_clean", "revenue", "order_count")
TOP_PRODUCTS_BY_REVENUE_COLUMNS: tuple[str, ...] = (
    "product_name",
    "revenue",
    "order_count",
)
FLAGGED_PCT_BY_CHANNEL_COLUMNS: tuple[str, ...] = (
    "channel",
    "flagged_orders",
    "total_orders",
    "flagged_pct",
)

INSIGHT_KEYS: tuple[str, ...] = (
    "revenue_by_channel",
    "order_count_by_status",
    "revenue_by_day",
    "top_products_by_revenue",
    "flagged_pct_by_channel",
)

_REVENUE_BY_CHANNEL_REQUIRED: tuple[str, ...] = (
    "channel",
    "order_status",
    "total_amount",
)
_ORDER_COUNT_BY_STATUS_REQUIRED: tuple[str, ...] = ("order_status",)
_REVENUE_BY_DAY_REQUIRED: tuple[str, ...] = (
    "order_date_clean",
    "order_status",
    "total_amount",
)
_TOP_PRODUCTS_REQUIRED: tuple[str, ...] = (
    "product_name",
    "order_status",
    "total_amount",
)
_FLAGGED_PCT_REQUIRED: tuple[str, ...] = ("channel", "validation_status")
_ALL_INSIGHT_REQUIRED: tuple[str, ...] = (
    "channel",
    "order_status",
    "total_amount",
    "order_date_clean",
    "product_name",
    "validation_status",
)


@dataclass(frozen=True)
class InsightsSummary:
    """High-level operational insight KPIs computed via DuckDB SQL."""

    total_revenue: Decimal
    non_cancelled_orders: int
    cancelled_orders: int
    active_days: int
    avg_daily_revenue: Decimal
    unparseable_date_orders: int
    top_channel: str | None
    top_channel_revenue: Decimal
    top_product: str | None
    top_product_revenue: Decimal
    highest_flagged_channel: str | None
    highest_flagged_pct: float


REVENUE_BY_CHANNEL_SQL: str = """
SELECT
    COALESCE(NULLIF(LOWER(TRIM(CAST(channel AS VARCHAR))), ''), '(unknown)') AS channel,
    CAST(
        COALESCE(
            SUM(
                COALESCE(
                    TRY_CAST(NULLIF(TRIM(CAST(total_amount AS VARCHAR)), '') AS DECIMAL(18, 4)),
                    CAST(0 AS DECIMAL(18, 4))
                )
            ),
            CAST(0 AS DECIMAL(18, 4))
        ) AS DOUBLE
    ) AS revenue,
    COUNT(*)::BIGINT AS order_count
FROM orders
WHERE COALESCE(LOWER(TRIM(CAST(order_status AS VARCHAR))), '') <> 'cancelled'
GROUP BY 1
ORDER BY revenue DESC, channel ASC
""".strip()

ORDER_COUNT_BY_STATUS_SQL: str = """
SELECT
    COALESCE(NULLIF(LOWER(TRIM(CAST(order_status AS VARCHAR))), ''), '(unknown)') AS order_status,
    COUNT(*)::BIGINT AS order_count
FROM orders
GROUP BY 1
ORDER BY order_count DESC, order_status ASC
""".strip()

REVENUE_BY_DAY_SQL: str = """
SELECT
    TRY_CAST(NULLIF(TRIM(CAST(order_date_clean AS VARCHAR)), '') AS DATE) AS order_date_clean,
    CAST(
        COALESCE(
            SUM(
                COALESCE(
                    TRY_CAST(NULLIF(TRIM(CAST(total_amount AS VARCHAR)), '') AS DECIMAL(18, 4)),
                    CAST(0 AS DECIMAL(18, 4))
                )
            ),
            CAST(0 AS DECIMAL(18, 4))
        ) AS DOUBLE
    ) AS revenue,
    COUNT(*)::BIGINT AS order_count
FROM orders
WHERE COALESCE(LOWER(TRIM(CAST(order_status AS VARCHAR))), '') <> 'cancelled'
  AND TRY_CAST(NULLIF(TRIM(CAST(order_date_clean AS VARCHAR)), '') AS DATE) IS NOT NULL
GROUP BY 1
ORDER BY order_date_clean ASC
""".strip()

_TOP_PRODUCTS_BY_REVENUE_BASE_SQL: str = """
SELECT
    COALESCE(NULLIF(TRIM(CAST(product_name AS VARCHAR)), ''), '(unknown)') AS product_name,
    CAST(
        COALESCE(
            SUM(
                COALESCE(
                    TRY_CAST(NULLIF(TRIM(CAST(total_amount AS VARCHAR)), '') AS DECIMAL(18, 4)),
                    CAST(0 AS DECIMAL(18, 4))
                )
            ),
            CAST(0 AS DECIMAL(18, 4))
        ) AS DOUBLE
    ) AS revenue,
    COUNT(*)::BIGINT AS order_count
FROM orders
WHERE COALESCE(LOWER(TRIM(CAST(order_status AS VARCHAR))), '') <> 'cancelled'
GROUP BY 1
ORDER BY revenue DESC, product_name ASC
""".strip()

TOP_PRODUCTS_BY_REVENUE_SQL: str = f"{_TOP_PRODUCTS_BY_REVENUE_BASE_SQL}\nLIMIT 10"

FLAGGED_PCT_BY_CHANNEL_SQL: str = """
SELECT
    COALESCE(NULLIF(LOWER(TRIM(CAST(channel AS VARCHAR))), ''), '(unknown)') AS channel,
    SUM(
        CASE
            WHEN LOWER(TRIM(CAST(validation_status AS VARCHAR))) = 'flagged' THEN 1
            ELSE 0
        END
    )::BIGINT AS flagged_orders,
    COUNT(*)::BIGINT AS total_orders,
    CAST(
        ROUND(
            100.0 * SUM(
                CASE
                    WHEN LOWER(TRIM(CAST(validation_status AS VARCHAR))) = 'flagged' THEN 1
                    ELSE 0
                END
            ) / COUNT(*),
            2
        ) AS DOUBLE
    ) AS flagged_pct
FROM orders
GROUP BY 1
ORDER BY flagged_pct DESC, total_orders DESC, channel ASC
""".strip()

INSIGHTS_OVERVIEW_SQL: str = """
WITH normalized AS (
    SELECT
        COALESCE(LOWER(TRIM(CAST(order_status AS VARCHAR))), '') AS norm_status,
        COALESCE(
            TRY_CAST(NULLIF(TRIM(CAST(total_amount AS VARCHAR)), '') AS DECIMAL(18, 4)),
            CAST(0 AS DECIMAL(18, 4))
        ) AS total_amount_dec,
        TRY_CAST(NULLIF(TRIM(CAST(order_date_clean AS VARCHAR)), '') AS DATE) AS parsed_date
    FROM orders
),
active_orders AS (
    SELECT
        total_amount_dec,
        parsed_date
    FROM normalized
    WHERE norm_status <> 'cancelled'
),
daily_totals AS (
    SELECT
        parsed_date,
        SUM(total_amount_dec) AS daily_revenue
    FROM active_orders
    WHERE parsed_date IS NOT NULL
    GROUP BY parsed_date
)
SELECT
    CAST(
        COALESCE(
            (SELECT SUM(total_amount_dec) FROM active_orders),
            CAST(0 AS DECIMAL(18, 4))
        ) AS DOUBLE
    ) AS total_revenue,
    (SELECT COUNT(*) FROM active_orders)::BIGINT AS non_cancelled_orders,
    (SELECT COUNT(*) FROM normalized WHERE norm_status = 'cancelled')::BIGINT AS cancelled_orders,
    (SELECT COUNT(*) FROM daily_totals)::BIGINT AS active_days,
    CAST(
        COALESCE((SELECT AVG(daily_revenue) FROM daily_totals), 0.0) AS DOUBLE
    ) AS avg_daily_revenue,
    (SELECT COUNT(*) FROM active_orders WHERE parsed_date IS NULL)::BIGINT AS unparseable_date_orders
""".strip()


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


def _build_orders_view(orders_df: pd.DataFrame, columns: Sequence[str]) -> pd.DataFrame:
    """Build a fresh DataFrame slice for DuckDB registration without mutating orders_df."""
    if orders_df.empty:
        return pd.DataFrame({col: pd.Series([], dtype="object") for col in columns})
    return pd.DataFrame({col: orders_df[col].tolist() for col in columns})


def query_revenue_by_channel(orders_df: pd.DataFrame) -> pd.DataFrame:
    """Compute non-cancelled revenue and order counts grouped by channel via DuckDB SQL."""
    _validate_columns(orders_df, _REVENUE_BY_CHANNEL_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _REVENUE_BY_CHANNEL_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        result_df = con.execute(REVENUE_BY_CHANNEL_SQL).df()

    return result_df.loc[:, list(REVENUE_BY_CHANNEL_COLUMNS)].copy()


def query_order_count_by_status(orders_df: pd.DataFrame) -> pd.DataFrame:
    """Compute order counts grouped by order_status via DuckDB SQL."""
    _validate_columns(orders_df, _ORDER_COUNT_BY_STATUS_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _ORDER_COUNT_BY_STATUS_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        result_df = con.execute(ORDER_COUNT_BY_STATUS_SQL).df()

    return result_df.loc[:, list(ORDER_COUNT_BY_STATUS_COLUMNS)].copy()


def query_revenue_by_day(orders_df: pd.DataFrame) -> pd.DataFrame:
    """Compute non-cancelled daily revenue using ``order_date_clean`` via DuckDB SQL."""
    _validate_columns(orders_df, _REVENUE_BY_DAY_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _REVENUE_BY_DAY_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        result_df = con.execute(REVENUE_BY_DAY_SQL).df()

    return result_df.loc[:, list(REVENUE_BY_DAY_COLUMNS)].copy()


def query_top_products_by_revenue(
    orders_df: pd.DataFrame,
    limit: int = 10,
) -> pd.DataFrame:
    """Compute top products by non-cancelled revenue via DuckDB SQL."""
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")
    _validate_columns(orders_df, _TOP_PRODUCTS_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _TOP_PRODUCTS_REQUIRED)

    query_sql = f"{_TOP_PRODUCTS_BY_REVENUE_BASE_SQL}\nLIMIT ?"
    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        result_df = con.execute(query_sql, [limit]).df()

    return result_df.loc[:, list(TOP_PRODUCTS_BY_REVENUE_COLUMNS)].copy()


def query_flagged_pct_by_channel(orders_df: pd.DataFrame) -> pd.DataFrame:
    """Compute flagged order percentage per channel via DuckDB SQL."""
    _validate_columns(orders_df, _FLAGGED_PCT_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _FLAGGED_PCT_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        result_df = con.execute(FLAGGED_PCT_BY_CHANNEL_SQL).df()

    return result_df.loc[:, list(FLAGGED_PCT_BY_CHANNEL_COLUMNS)].copy()


def compute_insights(
    orders_df: pd.DataFrame,
    reconciliation_df: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """Compute all Phase 5 operational summary tables using DuckDB SQL queries.

    Args:
        orders_df: Validated orders DataFrame from :func:`ops.validator.run_validation`.
        reconciliation_df: Optional reconciliation DataFrame (reserved for compatibility).

    Returns:
        Mapping keyed by :data:`INSIGHT_KEYS` containing DataFrames for each aggregation.
    """
    _ = reconciliation_df
    _validate_columns(orders_df, _ALL_INSIGHT_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _ALL_INSIGHT_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        revenue_by_channel = (
            con.execute(REVENUE_BY_CHANNEL_SQL)
            .df()
            .loc[:, list(REVENUE_BY_CHANNEL_COLUMNS)]
            .copy()
        )
        order_count_by_status = (
            con.execute(ORDER_COUNT_BY_STATUS_SQL)
            .df()
            .loc[:, list(ORDER_COUNT_BY_STATUS_COLUMNS)]
            .copy()
        )
        revenue_by_day = (
            con.execute(REVENUE_BY_DAY_SQL)
            .df()
            .loc[:, list(REVENUE_BY_DAY_COLUMNS)]
            .copy()
        )
        top_products_by_revenue = (
            con.execute(TOP_PRODUCTS_BY_REVENUE_SQL)
            .df()
            .loc[:, list(TOP_PRODUCTS_BY_REVENUE_COLUMNS)]
            .copy()
        )
        flagged_pct_by_channel = (
            con.execute(FLAGGED_PCT_BY_CHANNEL_SQL)
            .df()
            .loc[:, list(FLAGGED_PCT_BY_CHANNEL_COLUMNS)]
            .copy()
        )

    return {
        "revenue_by_channel": revenue_by_channel,
        "order_count_by_status": order_count_by_status,
        "revenue_by_day": revenue_by_day,
        "top_products_by_revenue": top_products_by_revenue,
        "flagged_pct_by_channel": flagged_pct_by_channel,
    }


def summarize_insights(orders_df: pd.DataFrame) -> InsightsSummary:
    """Compute headline operational KPIs using DuckDB SQL queries."""
    _validate_columns(orders_df, _ALL_INSIGHT_REQUIRED, "orders_df")
    orders_view = _build_orders_view(orders_df, _ALL_INSIGHT_REQUIRED)

    with duckdb.connect(":memory:") as con:
        con.register("orders", orders_view)
        overview_row = con.execute(INSIGHTS_OVERVIEW_SQL).fetchone()
        top_channel_row = con.execute(
            f"{REVENUE_BY_CHANNEL_SQL} LIMIT 1"
        ).fetchone()
        top_product_row = con.execute(
            f"{_TOP_PRODUCTS_BY_REVENUE_BASE_SQL}\nLIMIT 1"
        ).fetchone()
        highest_flagged_row = con.execute(
            f"{FLAGGED_PCT_BY_CHANNEL_SQL} LIMIT 1"
        ).fetchone()

    assert overview_row is not None
    total_revenue = _to_decimal(overview_row[0])
    non_cancelled_orders = int(overview_row[1])
    cancelled_orders = int(overview_row[2])
    active_days = int(overview_row[3])
    avg_daily_revenue = _to_decimal(overview_row[4])
    unparseable_date_orders = int(overview_row[5])

    top_channel = str(top_channel_row[0]) if top_channel_row is not None else None
    top_channel_revenue = (
        _to_decimal(top_channel_row[1]) if top_channel_row is not None else Decimal("0")
    )

    top_product = str(top_product_row[0]) if top_product_row is not None else None
    top_product_revenue = (
        _to_decimal(top_product_row[1]) if top_product_row is not None else Decimal("0")
    )

    highest_flagged_channel = (
        str(highest_flagged_row[0]) if highest_flagged_row is not None else None
    )
    highest_flagged_pct = (
        float(highest_flagged_row[3]) if highest_flagged_row is not None else 0.0
    )

    return InsightsSummary(
        total_revenue=total_revenue,
        non_cancelled_orders=non_cancelled_orders,
        cancelled_orders=cancelled_orders,
        active_days=active_days,
        avg_daily_revenue=avg_daily_revenue,
        unparseable_date_orders=unparseable_date_orders,
        top_channel=top_channel,
        top_channel_revenue=top_channel_revenue,
        top_product=top_product,
        top_product_revenue=top_product_revenue,
        highest_flagged_channel=highest_flagged_channel,
        highest_flagged_pct=highest_flagged_pct,
    )
