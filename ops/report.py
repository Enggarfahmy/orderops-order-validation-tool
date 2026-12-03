"""Multi-sheet Excel report generator module (Phase 6).

Exports a single downloadable ``.xlsx`` workbook containing four sheets:
``validated_orders``, ``issues_report``, ``reconciliation``, and ``summary``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import io
import math
from typing import Mapping, Sequence

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

from ops.reconcile import (
    RECONCILIATION_COLUMNS,
    RECONCILIATION_GROUP_META,
    RECONCILIATION_GROUPS,
    GroupSummary,
    summarize_reconciliation,
)
from ops.validator import (
    IMPLEMENTED_RULES,
    ISSUE_REPORT_COLUMNS,
    SEVERITY_LEVELS,
    ValidationResult,
    ValidationSummary,
    format_idr,
)

REPORT_SHEET_NAMES: tuple[str, ...] = (
    "validated_orders",
    "issues_report",
    "reconciliation",
    "summary",
)
REPORT_ISSUE_ACTION: str = "flagged"
REPORT_ISSUE_COLUMNS: tuple[str, ...] = (*ISSUE_REPORT_COLUMNS, "action")
RECONCILIATION_SKIPPED_MESSAGE: str = (
    "Reconciliation skipped - no payments file uploaded"
)
SUMMARY_COLUMNS: tuple[str, ...] = ("section", "metric", "value", "details")
XLSX_MIME_TYPE: str = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_ALIGNMENT = Alignment(horizontal="left", vertical="center")
_HEADER_BORDER = Border(
    bottom=Side(style="thin", color="D9D9D9"),
)
_IDR_INT_FORMAT = '"Rp "#,##0;-"Rp "#,##0;"Rp "0'
_IDR_DEC_FORMAT = '"Rp "#,##0.00;-"Rp "#,##0.00;"Rp "0.00'


def format_report_filename(generated_at: datetime | None = None) -> str:
    """Return the Excel report file name ``orderops_report_YYYYMMDD_HHMM.xlsx``."""
    ts = generated_at if generated_at is not None else datetime.now()
    return f"orderops_report_{ts.strftime('%Y%m%d_%H%M')}.xlsx"


def prepare_validated_orders_sheet(validated_orders: pd.DataFrame) -> pd.DataFrame:
    """Copy the F3 validated orders table, preserving row numbers and raw cell values."""
    df = validated_orders.copy()
    if "row_number" not in df.columns:
        if df.index.name == "row_number":
            row_numbers = [int(idx) for idx in df.index]
        else:
            row_numbers = list(range(2, len(df) + 2))
        df.insert(0, "row_number", row_numbers)
    return df.reset_index(drop=True)


def prepare_issues_report_sheet(issues_report: pd.DataFrame) -> pd.DataFrame:
    """Prepare the issues_report sheet with ``action='flagged'`` on every row."""
    if issues_report.empty and len(issues_report.columns) == 0:
        return pd.DataFrame(columns=list(REPORT_ISSUE_COLUMNS))

    missing = [col for col in ISSUE_REPORT_COLUMNS if col not in issues_report.columns]
    if missing:
        missing_str = ", ".join(missing)
        raise ValueError(
            f"issues_report is missing required column(s): {missing_str}"
        )

    df = issues_report.loc[:, list(ISSUE_REPORT_COLUMNS)].reset_index(drop=True).copy()
    df["action"] = [REPORT_ISSUE_ACTION] * len(df)
    return df


def prepare_reconciliation_sheet(reconciliation: pd.DataFrame | None) -> pd.DataFrame:
    """Prepare the F4 reconciliation sheet or a single skipped-explanation row."""
    if reconciliation is None:
        return pd.DataFrame({"message": [RECONCILIATION_SKIPPED_MESSAGE]})

    missing = [col for col in RECONCILIATION_COLUMNS if col not in reconciliation.columns]
    if missing:
        missing_str = ", ".join(missing)
        raise ValueError(
            f"reconciliation is missing required column(s): {missing_str}"
        )

    return reconciliation.loc[:, list(RECONCILIATION_COLUMNS)].reset_index(drop=True).copy()


def build_summary_dataframe(
    validation_summary: ValidationSummary,
    reconciliation: pd.DataFrame | None = None,
    *,
    reconciliation_summary: Mapping[str, GroupSummary] | None = None,
    generated_at: datetime | None = None,
) -> pd.DataFrame:
    """Build the 4-column summary sheet covering F2 counts, F4 counts, date, and R01-R10."""
    ts = generated_at if generated_at is not None else datetime.now()
    rows: list[dict[str, object]] = [
        {
            "section": "Report Metadata",
            "metric": "Processing Date",
            "value": ts.strftime("%Y-%m-%d"),
            "details": f"Generated at {ts.strftime('%Y-%m-%d %H:%M')}",
        }
    ]

    unparseable_details = (
        f"Unparseable total_amount rows: {validation_summary.unparseable_total_amount_count}"
        if validation_summary.unparseable_total_amount_count > 0
        else ""
    )
    rows.extend(
        [
            {
                "section": "Validation Dashboard (F2)",
                "metric": "Total Orders",
                "value": int(validation_summary.total_orders),
                "details": "",
            },
            {
                "section": "Validation Dashboard (F2)",
                "metric": "Total Order Value (IDR)",
                "value": format_idr(validation_summary.total_order_value),
                "details": unparseable_details,
            },
            {
                "section": "Validation Dashboard (F2)",
                "metric": "Clean Orders",
                "value": int(validation_summary.clean_orders),
                "details": "",
            },
            {
                "section": "Validation Dashboard (F2)",
                "metric": "Flagged Orders",
                "value": int(validation_summary.flagged_orders),
                "details": "",
            },
            {
                "section": "Validation Dashboard (F2)",
                "metric": "% Flagged",
                "value": f"{validation_summary.flagged_pct:.1f}%",
                "details": "",
            },
            {
                "section": "Validation Dashboard (F2)",
                "metric": "Total Issues",
                "value": int(validation_summary.total_issues),
                "details": "",
            },
        ]
    )
    for sev in SEVERITY_LEVELS:
        rows.append(
            {
                "section": "Validation Dashboard (F2)",
                "metric": f"{sev} Severity Issues",
                "value": int(validation_summary.severity_counts.get(sev, 0)),
                "details": "",
            }
        )

    if reconciliation_summary is None and reconciliation is None:
        rows.append(
            {
                "section": "Reconciliation (F4)",
                "metric": "Reconciliation Status",
                "value": "skipped",
                "details": RECONCILIATION_SKIPPED_MESSAGE,
            }
        )
    else:
        if reconciliation_summary is not None:
            recon_summary = reconciliation_summary
        else:
            assert reconciliation is not None
            recon_summary = summarize_reconciliation(reconciliation)

        total_findings = sum(group.count for group in recon_summary.values())
        rows.append(
            {
                "section": "Reconciliation (F4)",
                "metric": "Reconciliation Status",
                "value": "completed",
                "details": f"Total findings: {total_findings}",
            }
        )
        for group_key in RECONCILIATION_GROUPS:
            meta = RECONCILIATION_GROUP_META[group_key]
            gs = recon_summary[group_key]
            rows.append(
                {
                    "section": "Reconciliation (F4)",
                    "metric": f"{meta.label} ({group_key})",
                    "value": int(gs.count),
                    "details": f"{format_idr(gs.total_rupiah)} ({meta.value_caption})",
                }
            )

    for rule in IMPLEMENTED_RULES:
        rows.append(
            {
                "section": "Active Rules (R01-R10)",
                "metric": rule.code,
                "value": int(validation_summary.rule_counts.get(rule.code, 0)),
                "details": f"[{rule.severity}] {rule.label} — {rule.description}",
            }
        )

    return pd.DataFrame(rows, columns=list(SUMMARY_COLUMNS))


def _normalize_excel_value(value: object) -> object:
    """Convert pandas/numpy/Decimal cell values into clean openpyxl primitives."""
    if value is None:
        return ""
    if hasattr(value, "item") and not isinstance(value, (bytes, bytearray)):
        value = value.item()
    try:
        if bool(pd.isna(value)):
            return ""
    except (TypeError, ValueError):
        pass

    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            return ""
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        return value
    return str(value)


def _write_dataframe_sheet(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    df: pd.DataFrame,
    *,
    currency_columns: Sequence[str] = (),
    integer_columns: Sequence[str] = (),
) -> None:
    """Write a DataFrame to an openpyxl worksheet with styling and column auto-fit."""
    columns = [str(col) for col in df.columns]
    currency_set = set(currency_columns)
    integer_set = set(integer_columns)
    max_widths = [len(col) for col in columns]

    for col_idx, header in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = _HEADER_ALIGNMENT
        cell.border = _HEADER_BORDER

    ws.freeze_panes = "A2"

    for row_offset, row_values in enumerate(df.itertuples(index=False, name=None), start=2):
        for col_idx, (col_name, raw_val) in enumerate(zip(columns, row_values), start=1):
            norm_val = _normalize_excel_value(raw_val)
            cell = ws.cell(row=row_offset, column=col_idx)
            cell.value = norm_val

            if isinstance(norm_val, str) and norm_val.startswith("="):
                cell.data_type = "s"
            elif col_name in currency_set and isinstance(norm_val, (int, float)) and not isinstance(norm_val, bool):
                is_whole = isinstance(norm_val, int) or float(norm_val).is_integer()
                cell.number_format = _IDR_INT_FORMAT if is_whole else _IDR_DEC_FORMAT
            elif col_name in integer_set and isinstance(norm_val, int) and not isinstance(norm_val, bool):
                cell.number_format = "0" if col_name == "row_number" else "#,##0"

            display_len = len(str(norm_val))
            if display_len > max_widths[col_idx - 1]:
                max_widths[col_idx - 1] = display_len

    for col_idx, width in enumerate(max_widths, start=1):
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = max(12, min(60, width + 3))


def build_excel_report(
    validated_orders: pd.DataFrame,
    issues_report: pd.DataFrame,
    reconciliation: pd.DataFrame | None = None,
    summary: ValidationSummary | pd.DataFrame | None = None,
    *,
    reconciliation_summary: Mapping[str, GroupSummary] | None = None,
    generated_at: datetime | None = None,
) -> bytes:
    """Build the 4-sheet Excel workbook and return its raw ``.xlsx`` bytes."""
    validated_df = prepare_validated_orders_sheet(validated_orders)
    issues_df = prepare_issues_report_sheet(issues_report)
    recon_df = prepare_reconciliation_sheet(reconciliation)

    if isinstance(summary, pd.DataFrame):
        summary_df = summary.copy()
    elif isinstance(summary, ValidationSummary):
        summary_df = build_summary_dataframe(
            summary,
            reconciliation,
            reconciliation_summary=reconciliation_summary,
            generated_at=generated_at,
        )
    else:
        raise ValueError("summary must be a ValidationSummary or pandas DataFrame.")

    wb = openpyxl.Workbook()
    ws_validated = wb.active
    ws_validated.title = REPORT_SHEET_NAMES[0]
    _write_dataframe_sheet(
        ws_validated,
        validated_df,
        integer_columns=("row_number", "issue_count"),
    )

    ws_issues = wb.create_sheet(title=REPORT_SHEET_NAMES[1])
    _write_dataframe_sheet(
        ws_issues,
        issues_df,
        integer_columns=("row_number",),
    )

    ws_recon = wb.create_sheet(title=REPORT_SHEET_NAMES[2])
    recon_currency_cols = (
        ("total_amount", "payment_amount", "difference")
        if reconciliation is not None
        else ()
    )
    _write_dataframe_sheet(
        ws_recon,
        recon_df,
        currency_columns=recon_currency_cols,
    )

    ws_summary = wb.create_sheet(title=REPORT_SHEET_NAMES[3])
    _write_dataframe_sheet(ws_summary, summary_df)

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def generate_report(
    validation: ValidationResult,
    reconciliation: pd.DataFrame | None = None,
    *,
    reconciliation_summary: Mapping[str, GroupSummary] | None = None,
    generated_at: datetime | None = None,
) -> tuple[bytes, str]:
    """Generate the 4-sheet Excel report bytes and timestamped ``.xlsx`` file name."""
    ts = generated_at if generated_at is not None else datetime.now()
    report_bytes = build_excel_report(
        validation.validated_orders,
        validation.issues_report,
        reconciliation,
        validation.summary,
        reconciliation_summary=reconciliation_summary,
        generated_at=ts,
    )
    return report_bytes, format_report_filename(ts)
