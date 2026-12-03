"""OrderOps Streamlit UI (Loader + Validation Dashboard + Insights + Reconciliation + Export).

This module contains only Streamlit presentation code. All file parsing,
schema checks, business-logic validation, SQL reconciliation, filtering,
metric aggregations, and Excel export live in :mod:`ops.loader`,
:mod:`ops.validator`, :mod:`ops.reconcile`, :mod:`ops.insights`, and
:mod:`ops.report`.
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

import pandas as pd
import streamlit as st

from ops.insights import compute_insights, summarize_insights
from ops.loader import (
    MAX_FILE_SIZE_MB,
    OPTIONAL_ORDER_COLUMNS,
    OPTIONAL_PAYMENT_COLUMNS,
    REQUIRED_ORDER_COLUMNS,
    REQUIRED_PAYMENT_COLUMNS,
    LoadResult,
    format_file_size,
    load_orders,
    load_payments,
)
from ops.reconcile import (
    RECONCILIATION_GROUP_META,
    RECONCILIATION_GROUPS,
    GroupSummary,
    filter_reconciliation,
    reconcile_orders_and_payments,
    summarize_reconciliation,
)
from ops.report import XLSX_MIME_TYPE, generate_report
from ops.validator import (
    IMPLEMENTED_RULES,
    SEVERITY_LEVELS,
    VALIDATION_STATUSES,
    ValidationResult,
    filter_validated_orders,
    format_idr,
    run_validation,
)

SAMPLE_DATA_DIR = Path(__file__).resolve().parent / "sample_data"
SAMPLE_ORDERS_FILENAME = "sample_orders.csv"
SAMPLE_PAYMENTS_FILENAME = "sample_payments.csv"


def _pluralize(count: int, singular: str, plural: str | None = None) -> str:
    """Return singular or plural noun based on count."""
    if count == 1:
        return singular
    return plural if plural is not None else f"{singular}s"


def _clear_sample_mode() -> None:
    """Reset any active sample-data selection when the user uploads a file."""
    st.session_state["sample_mode"] = None


def _read_sample_file(filename: str) -> tuple[bytes | None, str | None]:
    """Safely read a bundled sample CSV file, returning (bytes, friendly_error)."""
    sample_path = SAMPLE_DATA_DIR / filename
    try:
        return sample_path.read_bytes(), None
    except OSError:
        return (
            None,
            f"The sample file '{filename}' could not be loaded from the sample data folder. "
            "Please upload a file manually or verify the sample data files are present.",
        )


def _render_sidebar() -> None:
    """Render schema and upload limit reference in the sidebar."""
    with st.sidebar:
        st.header("Upload Requirements")
        st.markdown(
            f"- **Supported formats:** CSV or XLSX\n"
            f"- **Maximum file size:** {MAX_FILE_SIZE_MB} MB per file\n"
            f"- **Currency:** Indonesian Rupiah (IDR)"
        )

        st.subheader("Orders Columns")
        st.markdown(
            "**Required:**\n"
            + "\n".join(f"- `{col}`" for col in REQUIRED_ORDER_COLUMNS)
        )
        st.markdown(
            "**Optional:**\n"
            + "\n".join(f"- `{col}`" for col in OPTIONAL_ORDER_COLUMNS)
        )

        st.subheader("Payments Columns (Optional File)")
        st.markdown(
            "**Required:**\n"
            + "\n".join(f"- `{col}`" for col in REQUIRED_PAYMENT_COLUMNS)
        )
        st.markdown(
            "**Optional:**\n"
            + "\n".join(f"- `{col}`" for col in OPTIONAL_PAYMENT_COLUMNS)
        )


def _render_load_result(result: LoadResult) -> None:
    """Render validation status, file metrics, and a 10-row preview for one file."""
    role_label = "Orders File" if result.file_kind == "orders" else "Payments File"
    st.subheader(f"{role_label}: {result.file_name}")

    if result.error is not None:
        st.error(result.error)
        return

    if result.missing_columns_message is not None:
        st.error(result.missing_columns_message)
    else:
        st.success(f"All required {result.file_kind} columns are present.")

    for warning in result.warnings:
        st.warning(warning)

    if result.optional_columns_absent:
        absent_list = ", ".join(f"`{col}`" for col in result.optional_columns_absent)
        col_noun = _pluralize(len(result.optional_columns_absent), "column")
        verb = "is" if len(result.optional_columns_absent) == 1 else "are"
        st.info(
            f"Optional {col_noun} not included: {absent_list}. "
            f"{'This column is' if len(result.optional_columns_absent) == 1 else 'These columns are'} "
            f"optional and not required ({verb} skipped automatically)."
        )

    col_name, col_rows, col_cols = st.columns(3)
    with col_name:
        st.metric("File Name", result.file_name)
        if result.sheet_name is not None:
            st.caption(f"Worksheet: `{result.sheet_name}`")
    with col_rows:
        st.metric("Rows", f"{result.row_count:,}")
    with col_cols:
        st.metric("Columns", f"{result.column_count:,}")

    st.caption(f"File size: {format_file_size(result.file_size_bytes)}")

    if result.preview is not None:
        preview_len = len(result.preview)
        st.caption(
            f"Preview (first {preview_len:,} of {result.row_count:,} "
            f"{_pluralize(result.row_count, 'row')} — "
            "`row_number` matches the original spreadsheet where header = row 1)"
        )
        st.dataframe(result.preview, width="stretch")


def _render_validation_dashboard(validation: ValidationResult) -> None:
    """Render the Validation Dashboard summary cards and issue preview."""
    summary = validation.summary
    st.header("Validation Dashboard")
    active_rule_codes = ", ".join(rule.code for rule in IMPLEMENTED_RULES)
    severity_breakdown = " · ".join(
        f"{sev}: {summary.severity_counts.get(sev, 0):,}" for sev in SEVERITY_LEVELS
    )
    st.caption(
        f"Business-logic validation summary across active rules ({active_rule_codes}) — "
        f"Issues by severity ({severity_breakdown})."
    )

    col_total, col_value, col_clean, col_flagged, col_pct = st.columns(5)
    with col_total:
        st.metric("Total Orders", f"{summary.total_orders:,}")
    with col_value:
        st.metric("Total Order Value", format_idr(summary.total_order_value))
    with col_clean:
        st.metric("Clean Orders", f"{summary.clean_orders:,}")
    with col_flagged:
        st.metric("Flagged Orders", f"{summary.flagged_orders:,}")
    with col_pct:
        st.metric("% Flagged", f"{summary.flagged_pct:.1f}%")

    if summary.unparseable_total_amount_count > 0:
        unparseable_n = summary.unparseable_total_amount_count
        st.caption(
            f"Note: {unparseable_n:,} {_pluralize(unparseable_n, 'row')} had an empty or "
            "non-numeric `total_amount` and could not be included in Total Order Value."
        )

    st.subheader("Flagged Issues by Rule")
    for row_rules in (IMPLEMENTED_RULES[:5], IMPLEMENTED_RULES[5:]):
        rule_cols = st.columns(len(row_rules))
        for col, rule in zip(rule_cols, row_rules):
            with col:
                st.metric(
                    f"{rule.code} · {rule.label}",
                    f"{summary.rule_counts.get(rule.code, 0):,}",
                )
                st.caption(f"Severity: {rule.severity}")

    if summary.total_issues > 0:
        with st.expander(
            f"Inspect flagged issue records ({summary.total_issues:,})",
            expanded=False,
        ):
            st.dataframe(validation.issues_report, width="stretch", hide_index=True)


def _render_validated_orders_section(validation: ValidationResult) -> None:
    """Render the filterable validated-orders table with computed validation columns."""
    st.subheader("Validated Orders")

    col_sev, col_rule, col_status = st.columns(3)
    with col_sev:
        selected_severities = st.multiselect(
            "Filter by severity",
            options=list(SEVERITY_LEVELS),
            default=[],
            placeholder="All severities",
        )
    with col_rule:
        selected_rules = st.multiselect(
            "Filter by rule code",
            options=[rule.code for rule in IMPLEMENTED_RULES],
            default=[],
            placeholder="All rule codes",
        )
    with col_status:
        selected_statuses = st.multiselect(
            "Filter by validation status",
            options=list(VALIDATION_STATUSES),
            default=[],
            placeholder="All statuses",
        )

    filtered_df = filter_validated_orders(
        validation,
        severities=selected_severities,
        rule_codes=selected_rules,
        validation_statuses=selected_statuses,
    )
    total_count = len(validation.validated_orders)
    st.caption(
        f"Showing {len(filtered_df):,} of {total_count:,} "
        f"{_pluralize(total_count, 'order')} "
        "(all original columns preserved alongside `order_date_clean`, `expected_total`, "
        "`validation_status`, `issue_count`, and `issues_summary`)"
    )
    st.dataframe(filtered_df, width="stretch")


def _render_insights_section(validated_orders: pd.DataFrame) -> None:
    """Render DuckDB SQL operational insights as KPI metric cards and native charts."""
    st.header("Operational Insights")
    st.caption(
        "Operational analytics aggregated with DuckDB SQL "
        "(revenue metrics exclude `cancelled` orders)."
    )

    try:
        insights = compute_insights(validated_orders)
        summary = summarize_insights(validated_orders)
    except Exception:
        st.error(
            "Could not calculate operational insights for this dataset. "
            "Please check that your orders file contains valid order status, channel, and amount columns."
        )
        return

    col_rev, col_avg, col_top_ch, col_flagged = st.columns(4)
    with col_rev:
        st.metric("Net Revenue (Excl. Cancelled)", format_idr(summary.total_revenue))
        st.caption(
            f"{summary.non_cancelled_orders:,} active · "
            f"{summary.cancelled_orders:,} cancelled"
        )
    with col_avg:
        st.metric("Average Daily Revenue", format_idr(summary.avg_daily_revenue))
        st.caption(
            f"Across {summary.active_days:,} order {_pluralize(summary.active_days, 'day')}"
        )
    with col_top_ch:
        st.metric("Top Channel", summary.top_channel or "N/A")
        st.caption(
            format_idr(summary.top_channel_revenue)
            if summary.top_channel is not None
            else "No active revenue"
        )
    with col_flagged:
        st.metric("Highest Flagged %", f"{summary.highest_flagged_pct:.1f}%")
        st.caption(
            f"Channel: {summary.highest_flagged_channel}"
            if summary.highest_flagged_channel is not None
            else "No channels"
        )

    revenue_by_channel = insights["revenue_by_channel"]
    order_count_by_status = insights["order_count_by_status"]
    revenue_by_day = insights["revenue_by_day"]
    top_products = insights["top_products_by_revenue"]
    flagged_pct_by_channel = insights["flagged_pct_by_channel"]

    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("Revenue by Channel")
        if revenue_by_channel.empty:
            st.info("No non-cancelled order revenue is available by channel.")
        else:
            st.bar_chart(
                revenue_by_channel,
                x="channel",
                y="revenue",
                x_label="Channel",
                y_label="Revenue (IDR)",
                sort=False,
                width="stretch",
            )

    with col_right:
        st.subheader("Order Count by Status")
        if order_count_by_status.empty:
            st.info("No orders are available to count by status.")
        else:
            st.bar_chart(
                order_count_by_status,
                x="order_status",
                y="order_count",
                x_label="Order Status",
                y_label="Orders",
                sort=False,
                width="stretch",
            )

    st.subheader("Revenue by Day")
    if revenue_by_day.empty:
        st.info("No non-cancelled orders with a valid order date are available to chart.")
    else:
        st.line_chart(
            revenue_by_day,
            x="order_date_clean",
            y="revenue",
            x_label="Order Date",
            y_label="Revenue (IDR)",
            width="stretch",
        )
    if summary.unparseable_date_orders > 0:
        bad_date_n = summary.unparseable_date_orders
        st.caption(
            f"Note: {bad_date_n:,} non-cancelled {_pluralize(bad_date_n, 'order')} had "
            "an unparseable `order_date_clean` value and could not be plotted on the daily trend."
        )

    col_prod, col_flag = st.columns(2)
    with col_prod:
        st.subheader("Top 10 Products by Revenue")
        if top_products.empty:
            st.info("No non-cancelled product revenue is available.")
        else:
            st.bar_chart(
                top_products,
                x="product_name",
                y="revenue",
                x_label="Product",
                y_label="Revenue (IDR)",
                horizontal=True,
                sort=False,
                width="stretch",
            )

    with col_flag:
        st.subheader("Flagged % per Channel")
        if flagged_pct_by_channel.empty:
            st.info("No channel validation data is available.")
        else:
            st.bar_chart(
                flagged_pct_by_channel,
                x="channel",
                y="flagged_pct",
                x_label="Channel",
                y_label="Flagged (%)",
                sort=False,
                width="stretch",
            )

    with st.expander("Inspect detailed insight tables", expanded=False):
        tab_ch, tab_st, tab_day, tab_prod, tab_flag = st.tabs(
            [
                "Revenue by Channel",
                "Orders by Status",
                "Revenue by Day",
                "Top 10 Products",
                "Flagged % per Channel",
            ]
        )
        with tab_ch:
            st.dataframe(revenue_by_channel, width="stretch", hide_index=True)
        with tab_st:
            st.dataframe(order_count_by_status, width="stretch", hide_index=True)
        with tab_day:
            st.dataframe(revenue_by_day, width="stretch", hide_index=True)
        with tab_prod:
            st.dataframe(top_products, width="stretch", hide_index=True)
        with tab_flag:
            st.dataframe(flagged_pct_by_channel, width="stretch", hide_index=True)


def _render_reconciliation_section(
    validated_orders: pd.DataFrame,
    payments_df: pd.DataFrame,
) -> tuple[pd.DataFrame | None, dict[str, GroupSummary] | None]:
    """Render the DuckDB SQL payment reconciliation summary and detail table."""
    st.header("Payment Reconciliation")
    st.caption(
        "Order-to-payment reconciliation powered by DuckDB SQL "
        "(only `payment_status = success` counts as money received; tolerance <= Rp 1)."
    )

    if "payment_status" not in payments_df.columns:
        st.warning(
            "Optional column `payment_status` is absent in the payments file, "
            "so no payment rows qualify as `success`."
        )

    try:
        reconciliation_df = reconcile_orders_and_payments(validated_orders, payments_df)
        summary = summarize_reconciliation(reconciliation_df)
    except Exception:
        st.error(
            "Could not reconcile orders against the payments file. "
            "Please verify that both files contain valid order IDs and numeric amount columns."
        )
        return None, None

    summary_cols = st.columns(len(RECONCILIATION_GROUPS))
    for col, group_key in zip(summary_cols, RECONCILIATION_GROUPS):
        group_info = RECONCILIATION_GROUP_META[group_key]
        group_summary = summary[group_key]
        with col:
            st.metric(group_info.label, f"{group_summary.count:,}")
            st.markdown(f"**{format_idr(group_summary.total_rupiah)}**")
            st.caption(group_info.value_caption)

    selected_groups = st.multiselect(
        "Filter by reconciliation group",
        options=list(RECONCILIATION_GROUPS),
        default=[],
        placeholder="All groups",
    )
    filtered_reconciliation = filter_reconciliation(
        reconciliation_df,
        groups=selected_groups,
    )

    total_findings = len(reconciliation_df)
    st.caption(
        f"Showing {len(filtered_reconciliation):,} of {total_findings:,} "
        f"reconciliation {_pluralize(total_findings, 'finding')}"
    )
    if filtered_reconciliation.empty:
        st.info("No reconciliation findings match the current selection.")
    else:
        st.dataframe(filtered_reconciliation, width="stretch", hide_index=True)

    return reconciliation_df, summary


def _render_export_section(
    validation: ValidationResult,
    reconciliation_df: pd.DataFrame | None,
    reconciliation_summary: dict[str, GroupSummary] | None,
) -> None:
    """Render the 4-sheet Excel report download section."""
    st.header("Export Report")
    recon_note = (
        "Includes payment reconciliation findings."
        if reconciliation_df is not None
        else "No payments file loaded — the `reconciliation` sheet will note that reconciliation was skipped."
    )
    st.caption(
        "Download a single `.xlsx` workbook with four sheets: "
        "`validated_orders`, `issues_report`, `reconciliation`, and `summary`. "
        + recon_note
    )

    try:
        report_bytes, file_name = generate_report(
            validation,
            reconciliation=reconciliation_df,
            reconciliation_summary=reconciliation_summary,
        )
    except Exception:
        st.error(
            "Could not build the Excel report for this dataset. "
            "Please review the uploaded file contents and try again."
        )
        return

    st.download_button(
        label="Download Excel Report (.xlsx)",
        data=report_bytes,
        file_name=file_name,
        mime=XLSX_MIME_TYPE,
        type="primary",
    )
    st.caption(f"Report file name: `{file_name}`")


def main() -> None:
    """Render the OrderOps file-loading, validation, insights, reconciliation, and export UI."""
    st.set_page_config(page_title="OrderOps", page_icon="📦", layout="wide")
    _render_sidebar()

    st.session_state.setdefault("sample_mode", None)

    st.title("OrderOps")
    st.caption(
        "Validate messy Indonesian e-commerce orders (CSV or XLSX, up to 20 MB), "
        "explore operational insights, reconcile orders against payments, and export a 4-sheet Excel report."
    )

    col_orders, col_payments = st.columns(2)
    with col_orders:
        orders_upload = st.file_uploader(
            "Orders file (required)",
            type=["csv", "xlsx"],
            key="orders_file",
            on_change=_clear_sample_mode,
            help=f"Upload a CSV or XLSX orders file (max {MAX_FILE_SIZE_MB} MB).",
        )
    with col_payments:
        payments_upload = st.file_uploader(
            "Payments file (optional)",
            type=["csv", "xlsx"],
            key="payments_file",
            on_change=_clear_sample_mode,
            help=f"Optionally upload a CSV or XLSX payments file (max {MAX_FILE_SIZE_MB} MB).",
        )

    col_try_orders, col_try_both, _ = st.columns([1.2, 1.5, 2.3])
    with col_try_orders:
        if st.button("Try with sample data", width="stretch"):
            st.session_state["sample_mode"] = "orders_only"
    with col_try_both:
        if st.button("Try with sample data + payments", width="stretch"):
            st.session_state["sample_mode"] = "orders_and_payments"

    orders_source: bytes | BinaryIO | None = None
    orders_name: str | None = None
    payments_source: bytes | BinaryIO | None = None
    payments_name: str | None = None
    sample_mode: str | None = st.session_state.get("sample_mode")

    if orders_upload is not None or payments_upload is not None:
        orders_source = orders_upload
        orders_name = orders_upload.name if orders_upload is not None else None
        payments_source = payments_upload
        payments_name = payments_upload.name if payments_upload is not None else None
    elif sample_mode in {"orders_only", "orders_and_payments"}:
        sample_orders_bytes, orders_read_err = _read_sample_file(SAMPLE_ORDERS_FILENAME)
        if orders_read_err is not None:
            st.error(orders_read_err)
            return
        orders_source = sample_orders_bytes
        orders_name = SAMPLE_ORDERS_FILENAME

        if sample_mode == "orders_and_payments":
            sample_payments_bytes, payments_read_err = _read_sample_file(
                SAMPLE_PAYMENTS_FILENAME
            )
            if payments_read_err is not None:
                st.error(payments_read_err)
            else:
                payments_source = sample_payments_bytes
                payments_name = SAMPLE_PAYMENTS_FILENAME

        banner_col, reset_col = st.columns([4, 1])
        with banner_col:
            mode_label = (
                "sample orders + sample payments"
                if payments_source is not None
                else "sample orders only"
            )
            st.info(
                f"Using built-in {mode_label}. Upload your own file above at any time to replace it."
            )
        with reset_col:
            if st.button("Clear sample data", width="stretch"):
                st.session_state["sample_mode"] = None
                st.rerun()

    if orders_source is None and payments_source is None:
        st.info(
            "Upload an orders CSV or XLSX file above to get started, or click "
            "\"Try with sample data\" or \"Try with sample data + payments\" to explore a realistic Indonesian marketplace dataset."
        )
        return

    st.divider()

    validation: ValidationResult | None = None
    if orders_source is not None and orders_name is not None:
        try:
            orders_result = load_orders(orders_source, orders_name)
        except Exception:
            st.error(
                f"We could not read '{orders_name}'. Please verify that it is a valid CSV or XLSX file and try again."
            )
            return

        _render_load_result(orders_result)
        if orders_result.is_valid and orders_result.df is not None:
            st.divider()
            try:
                validation = run_validation(orders_result.df)
            except Exception:
                st.error(
                    "We encountered a problem while validating the orders data. "
                    "Please check that all column formats are readable and try again."
                )
                return

            _render_validation_dashboard(validation)
            st.divider()
            _render_validated_orders_section(validation)
            st.divider()
            _render_insights_section(validation.validated_orders)
    else:
        st.warning(
            "An orders file is required before payments can be reconciled. "
            "Please upload an orders CSV or XLSX file."
        )

    reconciliation_df: pd.DataFrame | None = None
    reconciliation_summary: dict[str, GroupSummary] | None = None
    if payments_source is not None and payments_name is not None:
        st.divider()
        try:
            payments_result = load_payments(payments_source, payments_name)
        except Exception:
            st.error(
                f"We could not read '{payments_name}'. Please verify that it is a valid CSV or XLSX file and try again."
            )
            payments_result = None

        if payments_result is not None:
            _render_load_result(payments_result)
            if (
                validation is not None
                and payments_result.is_valid
                and payments_result.df is not None
            ):
                st.divider()
                reconciliation_df, reconciliation_summary = _render_reconciliation_section(
                    validation.validated_orders,
                    payments_result.df,
                )

    if validation is not None:
        st.divider()
        _render_export_section(
            validation,
            reconciliation_df,
            reconciliation_summary,
        )


if __name__ == "__main__":
    main()
