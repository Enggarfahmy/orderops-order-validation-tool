"""File loading and schema validation for OrderOps (Phase 1 / F1).

Loads e-commerce orders and optional payment files from CSV or XLSX uploads
(max 20 MB), checks required and optional columns, reports missing columns in
plain language, preserves raw cell strings and original spreadsheet row numbers
(header = row 1, first data row = row 2), and builds a 10-row preview.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
from pathlib import Path
from typing import BinaryIO, Literal, Sequence
import zipfile

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException
import pandas as pd

FileKind = Literal["orders", "payments"]

MAX_FILE_SIZE_MB: int = 20
MAX_FILE_SIZE_BYTES: int = MAX_FILE_SIZE_MB * 1024 * 1024
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".csv", ".xlsx")
PREVIEW_ROW_COUNT: int = 10

REQUIRED_ORDER_COLUMNS: tuple[str, ...] = (
    "order_id",
    "order_date",
    "customer_name",
    "customer_phone",
    "product_name",
    "quantity",
    "unit_price",
    "discount_amount",
    "shipping_cost",
    "total_amount",
    "channel",
    "order_status",
    "payment_status",
)
OPTIONAL_ORDER_COLUMNS: tuple[str, ...] = ("customer_email",)

REQUIRED_PAYMENT_COLUMNS: tuple[str, ...] = (
    "payment_id",
    "order_id",
    "payment_date",
    "payment_amount",
    "payment_method",
)
OPTIONAL_PAYMENT_COLUMNS: tuple[str, ...] = ("payment_status",)

_CSV_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "cp1252", "latin-1")


@dataclass(frozen=True)
class ColumnCheckResult:
    """Outcome of comparing actual headers against required and optional columns."""

    missing_required: tuple[str, ...]
    optional_present: tuple[str, ...]
    optional_absent: tuple[str, ...]
    extra_columns: tuple[str, ...]
    near_matches: dict[str, str]


@dataclass(frozen=True)
class LoadResult:
    """Structured result returned after loading an orders or payments file."""

    file_name: str
    file_kind: FileKind
    file_size_bytes: int
    df: pd.DataFrame | None
    row_count: int
    column_count: int
    columns: tuple[str, ...]
    missing_required_columns: tuple[str, ...]
    optional_columns_present: tuple[str, ...]
    optional_columns_absent: tuple[str, ...]
    extra_columns: tuple[str, ...]
    preview: pd.DataFrame | None
    error: str | None = None
    missing_columns_message: str | None = None
    warnings: tuple[str, ...] = ()
    sheet_name: str | None = None

    @property
    def is_valid(self) -> bool:
        """Return True when the file parsed cleanly and has all required columns."""
        return (
            self.error is None
            and not self.missing_required_columns
            and self.df is not None
        )


def format_file_size(size_bytes: int) -> str:
    """Format a byte count as a human-readable size string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def validate_file_metadata(file_name: str, file_size_bytes: int) -> str | None:
    """Validate file extension and size limit; return an error message or None."""
    suffix = Path(file_name).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        ext_display = suffix if suffix else "no extension"
        return (
            f"Unsupported file type ({ext_display}) for '{file_name}'. "
            "Please upload a .csv or .xlsx file."
        )

    if file_size_bytes == 0:
        return f"The file '{file_name}' is empty (0 bytes). Please upload a non-empty file."

    if file_size_bytes > MAX_FILE_SIZE_BYTES:
        actual_mb = file_size_bytes / (1024 * 1024)
        return (
            f"The file '{file_name}' is {actual_mb:.2f} MB, which exceeds the "
            f"{MAX_FILE_SIZE_MB} MB upload limit."
        )

    return None


def _detect_csv_delimiter(first_line: str) -> str:
    """Choose ';' for semicolon-delimited CSVs (common in Indonesian Excel exports) or ','."""
    if first_line.count(";") > first_line.count(","):
        return ";"
    return ","


def _deduplicate_headers(raw_headers: Sequence[str]) -> tuple[list[str], list[str]]:
    """Make column names unique without dropping data, returning (headers, warnings)."""
    deduped: list[str] = []
    seen: set[str] = set()
    duplicates_found: list[str] = []

    for idx, raw in enumerate(raw_headers):
        base = raw if raw != "" else f"Unnamed: {idx}"
        if base not in seen:
            deduped.append(base)
            seen.add(base)
            continue

        if raw != "" and raw not in duplicates_found:
            duplicates_found.append(raw)

        suffix = 1
        candidate = f"{base}.{suffix}"
        while candidate in seen:
            suffix += 1
            candidate = f"{base}.{suffix}"
        deduped.append(candidate)
        seen.add(candidate)

    warnings: list[str] = []
    if duplicates_found:
        dup_list = ", ".join(f"`{col}`" for col in duplicates_found)
        warnings.append(
            f"Duplicate column header(s) detected ({dup_list}); "
            "renamed duplicates with a numeric suffix so all columns remain visible."
        )
    return deduped, warnings


def _decode_csv_text(file_bytes: bytes) -> tuple[str, str]:
    """Decode CSV bytes using UTF-8-SIG, CP1252, or Latin-1, returning (text, encoding)."""
    for encoding in _CSV_ENCODINGS:
        try:
            return file_bytes.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("latin-1"), "latin-1"


def _read_csv_bytes(file_bytes: bytes) -> tuple[pd.DataFrame, list[str]]:
    """Parse raw CSV bytes into a DataFrame preserving strings and spreadsheet row numbers."""
    decoded_text, encoding = _decode_csv_text(file_bytes)
    lines = decoded_text.splitlines()
    if not lines or not lines[0].strip():
        raise ValueError("The CSV file is empty and has no header row.")

    first_line = lines[0]
    delimiter = _detect_csv_delimiter(first_line)
    warnings: list[str] = []

    raw_header_tokens = next(csv.reader([first_line], delimiter=delimiter), [])
    _, dup_warnings = _deduplicate_headers(raw_header_tokens)
    warnings.extend(dup_warnings)

    try:
        df = pd.read_csv(
            io.BytesIO(file_bytes),
            sep=delimiter,
            encoding=encoding,
            dtype=str,
            keep_default_na=False,
            skip_blank_lines=False,
        )
    except pd.errors.EmptyDataError as exc:
        raise ValueError("The CSV file is empty and has no readable header row.") from exc
    except pd.errors.ParserError as exc:
        raise ValueError(f"Could not parse the CSV structure: {exc}") from exc

    df.columns = [str(col) for col in df.columns]
    df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df, warnings


def _read_xlsx_bytes(file_bytes: bytes) -> tuple[pd.DataFrame, str, list[str]]:
    """Parse raw XLSX bytes into a DataFrame preserving strings and spreadsheet row numbers."""
    warnings: list[str] = []
    try:
        wb = openpyxl.load_workbook(
            io.BytesIO(file_bytes),
            read_only=True,
            data_only=True,
        )
    except (zipfile.BadZipFile, InvalidFileException, OSError, ValueError) as exc:
        raise ValueError(
            "Could not open the Excel (.xlsx) file. Please verify it is a valid, uncorrupted .xlsx workbook."
        ) from exc

    try:
        if not wb.sheetnames:
            raise ValueError("The Excel workbook contains no worksheets.")

        sheet_name = wb.sheetnames[0]
        if len(wb.sheetnames) > 1:
            sheets_list = ", ".join(wb.sheetnames)
            warnings.append(
                f"Workbook has {len(wb.sheetnames)} sheets ({sheets_list}). "
                f"Loaded the first sheet '{sheet_name}'."
            )

        ws = wb[sheet_name]
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    if not rows:
        raise ValueError(f"The Excel sheet '{sheet_name}' is empty and has no header row.")

    raw_header = rows[0]
    if all(cell is None or str(cell).strip() == "" for cell in raw_header):
        raise ValueError(
            f"Row 1 in sheet '{sheet_name}' is empty; expected column headers on row 1."
        )

    data_rows = rows[1:]
    max_width = max([len(raw_header)] + [len(r) for r in data_rows])

    # Trim trailing columns only when both the header cell and every data cell are None.
    last_non_none_col = -1
    for col_idx in range(max_width):
        header_val = raw_header[col_idx] if col_idx < len(raw_header) else None
        if header_val is not None:
            last_non_none_col = col_idx
            continue
        if any(col_idx < len(r) and r[col_idx] is not None for r in data_rows):
            last_non_none_col = col_idx

    effective_width = last_non_none_col + 1
    if effective_width <= 0:
        raise ValueError(f"The Excel sheet '{sheet_name}' has no usable columns.")

    raw_headers: list[str] = []
    for col_idx in range(effective_width):
        header_val = raw_header[col_idx] if col_idx < len(raw_header) else None
        if header_val is None or str(header_val) == "":
            raw_headers.append(f"Unnamed: {col_idx}")
        else:
            raw_headers.append(str(header_val))

    headers, dup_warnings = _deduplicate_headers(raw_headers)
    warnings.extend(dup_warnings)

    normalized_rows: list[list[str]] = []
    for row in data_rows:
        normalized_rows.append(
            [
                "" if (col_idx >= len(row) or row[col_idx] is None) else str(row[col_idx])
                for col_idx in range(effective_width)
            ]
        )

    df = pd.DataFrame(normalized_rows, columns=headers, dtype=str)
    df.index = pd.RangeIndex(start=2, stop=len(df) + 2, name="row_number")
    return df, sheet_name, warnings


def check_columns(
    actual_columns: Sequence[str],
    required_columns: Sequence[str],
    optional_columns: Sequence[str] = (),
) -> ColumnCheckResult:
    """Compare actual column names against required and optional schema columns."""
    actual_set = set(actual_columns)
    expected_set = set(required_columns) | set(optional_columns)

    missing_required = tuple(col for col in required_columns if col not in actual_set)
    optional_present = tuple(col for col in optional_columns if col in actual_set)
    optional_absent = tuple(col for col in optional_columns if col not in actual_set)
    extra_columns = tuple(col for col in actual_columns if col not in expected_set)

    normalized_actual: dict[str, str] = {}
    for col in actual_columns:
        key = col.strip().lower()
        if key not in normalized_actual:
            normalized_actual[key] = col

    near_matches: dict[str, str] = {}
    for missing in missing_required:
        candidate = normalized_actual.get(missing.strip().lower())
        if candidate is not None:
            near_matches[missing] = candidate

    return ColumnCheckResult(
        missing_required=missing_required,
        optional_present=optional_present,
        optional_absent=optional_absent,
        extra_columns=extra_columns,
        near_matches=near_matches,
    )


def format_missing_columns_message(
    file_kind: FileKind,
    file_name: str,
    check: ColumnCheckResult,
) -> str | None:
    """Format a plain-language report listing every missing required column."""
    if not check.missing_required:
        return None

    count = len(check.missing_required)
    noun = "column" if count == 1 else "columns"
    lines = [
        f"The {file_kind} file '{file_name}' is missing {count} required {noun}:"
    ]
    for col in check.missing_required:
        near = check.near_matches.get(col)
        if near is not None:
            lines.append(
                f"- `{col}` (found `{near}` — column names must match exactly)"
            )
        else:
            lines.append(f"- `{col}`")

    return "\n".join(lines)


def _extract_bytes(file_source: bytes | BinaryIO) -> bytes:
    """Read raw bytes from bytes or a file-like binary stream without losing content."""
    if isinstance(file_source, (bytes, bytearray, memoryview)):
        return bytes(file_source)
    if hasattr(file_source, "getvalue"):
        return bytes(file_source.getvalue())  # type: ignore[attr-defined]
    if hasattr(file_source, "seek"):
        file_source.seek(0)
    return file_source.read()


def _schema_for_kind(file_kind: FileKind) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (required_columns, optional_columns) for the given file kind."""
    if file_kind == "orders":
        return REQUIRED_ORDER_COLUMNS, OPTIONAL_ORDER_COLUMNS
    if file_kind == "payments":
        return REQUIRED_PAYMENT_COLUMNS, OPTIONAL_PAYMENT_COLUMNS
    raise ValueError(f"Unsupported file_kind: {file_kind!r}")


def _failure_result(
    *,
    file_name: str,
    file_kind: FileKind,
    file_size_bytes: int,
    error: str,
) -> LoadResult:
    """Construct a LoadResult for a file that failed validation or parsing."""
    return LoadResult(
        file_name=file_name,
        file_kind=file_kind,
        file_size_bytes=file_size_bytes,
        df=None,
        row_count=0,
        column_count=0,
        columns=(),
        missing_required_columns=(),
        optional_columns_present=(),
        optional_columns_absent=(),
        extra_columns=(),
        preview=None,
        error=error,
    )


def load_file(
    file_source: bytes | BinaryIO,
    file_name: str,
    file_kind: FileKind,
    preview_rows: int = PREVIEW_ROW_COUNT,
) -> LoadResult:
    """Load and schema-check an orders or payments CSV/XLSX upload.

    Args:
        file_source: Raw file bytes or a binary file-like object.
        file_name: Original uploaded filename (used for extension checks and messages).
        file_kind: Either ``"orders"`` or ``"payments"``.
        preview_rows: Number of rows to include in ``LoadResult.preview`` (default 10).

    Returns:
        A :class:`LoadResult` describing file metadata, column checks, warnings/errors,
        the preserved raw DataFrame, and the preview slice.
    """
    raw_bytes = _extract_bytes(file_source)
    file_size_bytes = len(raw_bytes)

    meta_error = validate_file_metadata(file_name, file_size_bytes)
    if meta_error is not None:
        return _failure_result(
            file_name=file_name,
            file_kind=file_kind,
            file_size_bytes=file_size_bytes,
            error=meta_error,
        )

    suffix = Path(file_name).suffix.lower()
    sheet_name: str | None = None
    try:
        if suffix == ".csv":
            df, warnings = _read_csv_bytes(raw_bytes)
        else:
            df, sheet_name, warnings = _read_xlsx_bytes(raw_bytes)
    except ValueError as exc:
        return _failure_result(
            file_name=file_name,
            file_kind=file_kind,
            file_size_bytes=file_size_bytes,
            error=str(exc),
        )

    required_cols, optional_cols = _schema_for_kind(file_kind)
    actual_columns = tuple(str(col) for col in df.columns)
    col_check = check_columns(actual_columns, required_cols, optional_cols)
    missing_msg = format_missing_columns_message(file_kind, file_name, col_check)

    if len(df) == 0:
        warnings.append("File contains headers but 0 data rows.")

    return LoadResult(
        file_name=file_name,
        file_kind=file_kind,
        file_size_bytes=file_size_bytes,
        df=df,
        row_count=len(df),
        column_count=len(actual_columns),
        columns=actual_columns,
        missing_required_columns=col_check.missing_required,
        optional_columns_present=col_check.optional_present,
        optional_columns_absent=col_check.optional_absent,
        extra_columns=col_check.extra_columns,
        preview=df.head(preview_rows),
        error=None,
        missing_columns_message=missing_msg,
        warnings=tuple(warnings),
        sheet_name=sheet_name,
    )


def load_orders(file_source: bytes | BinaryIO, file_name: str) -> LoadResult:
    """Load an orders CSV or XLSX file and validate required order columns."""
    return load_file(file_source=file_source, file_name=file_name, file_kind="orders")


def load_payments(file_source: bytes | BinaryIO, file_name: str) -> LoadResult:
    """Load a payments CSV or XLSX file and validate required payment columns."""
    return load_file(file_source=file_source, file_name=file_name, file_kind="payments")
