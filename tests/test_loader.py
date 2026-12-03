"""Unit tests for OrderOps Phase 1 (file loader)."""

from __future__ import annotations

import io
import unittest

import openpyxl
import pandas as pd

from ops.loader import (
    MAX_FILE_SIZE_BYTES,
    OPTIONAL_ORDER_COLUMNS,
    REQUIRED_ORDER_COLUMNS,
    REQUIRED_PAYMENT_COLUMNS,
    load_orders,
    load_payments,
)

ORDER_COLUMNS_WITH_OPTIONAL = (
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
)


def _sample_order_row(idx: int) -> dict[str, str]:
    return {
        "order_id": f"ORD-{1000 + idx}",
        "order_date": f"2026-11-{idx:02d}",
        "customer_name": f"Pelanggan {idx}",
        "customer_phone": f"08120000{idx:04d}",
        "customer_email": f"pelanggan{idx}@example.id",
        "product_name": f"Produk Nusantara {idx}",
        "quantity": "2",
        "unit_price": "100000",
        "discount_amount": "10000",
        "shipping_cost": "15000",
        "total_amount": "205000",
        "channel": "Tokopedia",
        "order_status": "completed",
        "payment_status": "paid",
    }


def _sample_payment_row(idx: int) -> dict[str, str]:
    return {
        "payment_id": f"PAY-{5000 + idx}",
        "order_id": f"ORD-{1000 + idx}",
        "payment_date": f"2026-11-{idx:02d}",
        "payment_amount": "205000",
        "payment_method": "QRIS",
        "payment_status": "settled",
    }


def _rows_to_csv_bytes(
    headers: list[str] | tuple[str, ...],
    rows: list[list[str]],
    *,
    delimiter: str = ",",
    encoding: str = "utf-8",
    trailing_newline: bool = True,
) -> bytes:
    lines = [delimiter.join(headers)]
    for row in rows:
        lines.append(delimiter.join(row))
    text = "\n".join(lines) + ("\n" if trailing_newline else "")
    return text.encode(encoding)


def _sheets_to_xlsx_bytes(
    sheets: list[tuple[str, list[list[object]]]],
) -> bytes:
    wb = openpyxl.Workbook()
    first_sheet = wb.active
    first_sheet.title = sheets[0][0]
    for row in sheets[0][1]:
        first_sheet.append(row)

    for sheet_name, sheet_rows in sheets[1:]:
        ws = wb.create_sheet(title=sheet_name)
        for row in sheet_rows:
            ws.append(row)

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class TestOrdersAndPaymentsLoader(unittest.TestCase):
    """Tests covering Phase 1 F1 loader requirements and edge cases."""

    def test_valid_orders_csv_12_rows_preview_and_row_numbers(self) -> None:
        rows = [
            [_sample_order_row(i)[col] for col in ORDER_COLUMNS_WITH_OPTIONAL]
            for i in range(1, 13)
        ]
        csv_bytes = _rows_to_csv_bytes(ORDER_COLUMNS_WITH_OPTIONAL, rows)

        result = load_orders(csv_bytes, "orders.csv")

        self.assertTrue(result.is_valid)
        self.assertIsNone(result.error)
        self.assertIsNone(result.missing_columns_message)
        self.assertEqual(result.file_name, "orders.csv")
        self.assertEqual(result.file_kind, "orders")
        self.assertEqual(result.row_count, 12)
        self.assertEqual(result.column_count, 14)
        self.assertEqual(result.optional_columns_present, OPTIONAL_ORDER_COLUMNS)
        self.assertEqual(result.optional_columns_absent, ())
        self.assertIsNotNone(result.preview)
        assert result.preview is not None
        self.assertEqual(len(result.preview), 10)
        self.assertEqual(result.preview.index.name, "row_number")
        self.assertEqual(result.preview.index.tolist(), list(range(2, 12)))
        # Preserve leading zeros and exact string values
        assert result.df is not None
        self.assertEqual(result.df.loc[2, "customer_phone"], "081200000001")
        self.assertEqual(result.df.loc[13, "order_id"], "ORD-1012")

    def test_valid_orders_csv_without_optional_customer_email(self) -> None:
        rows = [
            [_sample_order_row(i)[col] for col in REQUIRED_ORDER_COLUMNS]
            for i in range(1, 4)
        ]
        csv_bytes = _rows_to_csv_bytes(REQUIRED_ORDER_COLUMNS, rows)

        result = load_orders(csv_bytes, "orders_no_email.CSV")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.row_count, 3)
        self.assertEqual(result.column_count, len(REQUIRED_ORDER_COLUMNS))
        self.assertEqual(result.optional_columns_present, ())
        self.assertEqual(result.optional_columns_absent, ("customer_email",))

    def test_valid_orders_xlsx_preserves_blank_rows_leading_zeros_and_sheet_warning(
        self,
    ) -> None:
        r1 = [_sample_order_row(1)[col] for col in ORDER_COLUMNS_WITH_OPTIONAL]
        blank_row: list[object] = [None] * len(ORDER_COLUMNS_WITH_OPTIONAL)
        r3 = [_sample_order_row(2)[col] for col in ORDER_COLUMNS_WITH_OPTIONAL]
        xlsx_bytes = _sheets_to_xlsx_bytes(
            [
                ("OrdersNov", [list(ORDER_COLUMNS_WITH_OPTIONAL), r1, blank_row, r3]),
                ("Notes", [["info"], ["secondary sheet"]]),
            ]
        )

        result = load_orders(io.BytesIO(xlsx_bytes), "orders_nov.xlsx")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.sheet_name, "OrdersNov")
        self.assertEqual(result.row_count, 3)
        self.assertEqual(result.column_count, 14)
        self.assertTrue(
            any("2 sheets" in w and "OrdersNov" in w for w in result.warnings)
        )
        assert result.df is not None
        self.assertEqual(result.df.index.tolist(), [2, 3, 4])
        self.assertEqual(result.df.loc[2, "customer_phone"], "081200000001")
        self.assertEqual(result.df.loc[3, "order_id"], "")
        self.assertEqual(result.df.loc[4, "order_id"], "ORD-1002")

    def test_valid_payments_csv_and_xlsx(self) -> None:
        payment_cols = (*REQUIRED_PAYMENT_COLUMNS, "payment_status")
        rows = [
            [_sample_payment_row(i)[col] for col in payment_cols]
            for i in range(1, 5)
        ]
        csv_bytes = _rows_to_csv_bytes(payment_cols, rows)
        xlsx_bytes = _sheets_to_xlsx_bytes([("Payments", [list(payment_cols), *rows])])

        csv_result = load_payments(csv_bytes, "payments.csv")
        xlsx_result = load_payments(xlsx_bytes, "payments.XLSX")

        for res in (csv_result, xlsx_result):
            self.assertTrue(res.is_valid)
            self.assertEqual(res.file_kind, "payments")
            self.assertEqual(res.row_count, 4)
            self.assertEqual(res.column_count, 6)
            self.assertEqual(res.missing_required_columns, ())

    def test_missing_required_columns_orders_and_payments(self) -> None:
        order_cols = [
            c
            for c in ORDER_COLUMNS_WITH_OPTIONAL
            if c not in {"shipping_cost", "payment_status"}
        ]
        order_rows = [[_sample_order_row(1)[c] for c in order_cols]]
        order_res = load_orders(
            _rows_to_csv_bytes(order_cols, order_rows),
            "bad_orders.csv",
        )

        self.assertFalse(order_res.is_valid)
        self.assertIsNone(order_res.error)
        self.assertEqual(
            order_res.missing_required_columns,
            ("shipping_cost", "payment_status"),
        )
        assert order_res.missing_columns_message is not None
        self.assertIn("shipping_cost", order_res.missing_columns_message)
        self.assertIn("payment_status", order_res.missing_columns_message)
        self.assertIn("bad_orders.csv", order_res.missing_columns_message)
        self.assertEqual(order_res.row_count, 1)
        self.assertEqual(order_res.column_count, len(order_cols))
        self.assertIsNotNone(order_res.preview)

        pay_cols = [c for c in REQUIRED_PAYMENT_COLUMNS if c != "payment_amount"]
        pay_rows = [[_sample_payment_row(1)[c] for c in pay_cols]]
        pay_res = load_payments(
            _rows_to_csv_bytes(pay_cols, pay_rows),
            "bad_payments.csv",
        )

        self.assertFalse(pay_res.is_valid)
        self.assertEqual(pay_res.missing_required_columns, ("payment_amount",))
        assert pay_res.missing_columns_message is not None
        self.assertIn("payment_amount", pay_res.missing_columns_message)

    def test_near_match_column_hint_without_silently_renaming(self) -> None:
        headers = [
            "Order_ID" if c == "order_id" else c for c in ORDER_COLUMNS_WITH_OPTIONAL
        ]
        row = [_sample_order_row(1)[c] for c in ORDER_COLUMNS_WITH_OPTIONAL]
        result = load_orders(_rows_to_csv_bytes(headers, [row]), "case_mismatch.csv")

        self.assertFalse(result.is_valid)
        self.assertEqual(result.missing_required_columns, ("order_id",))
        assert result.missing_columns_message is not None
        self.assertIn("order_id", result.missing_columns_message)
        self.assertIn("Order_ID", result.missing_columns_message)
        # Ensure original header was not silently renamed
        self.assertIn("Order_ID", result.columns)
        self.assertNotIn("order_id", result.columns)

    def test_blank_line_preservation_and_eof_newline_in_csv(self) -> None:
        header = ",".join(REQUIRED_ORDER_COLUMNS)
        row_2 = ",".join(_sample_order_row(1)[c] for c in REQUIRED_ORDER_COLUMNS)
        row_4 = ",".join(_sample_order_row(2)[c] for c in REQUIRED_ORDER_COLUMNS)
        csv_text = f"{header}\n{row_2}\n\n{row_4}\n"

        result = load_orders(csv_text.encode("utf-8"), "with_blank_line.csv")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.row_count, 3)
        assert result.df is not None
        self.assertEqual(result.df.index.tolist(), [2, 3, 4])
        self.assertEqual(result.df.loc[2, "order_id"], "ORD-1001")
        self.assertEqual(result.df.loc[3, "order_id"], "")
        self.assertEqual(result.df.loc[4, "order_id"], "ORD-1002")

    def test_utf8_bom_and_semicolon_delimiter_csv(self) -> None:
        rows = [
            [_sample_order_row(i)[col] for col in ORDER_COLUMNS_WITH_OPTIONAL]
            for i in range(1, 3)
        ]
        csv_bytes = _rows_to_csv_bytes(
            ORDER_COLUMNS_WITH_OPTIONAL,
            rows,
            delimiter=";",
            encoding="utf-8-sig",
        )

        result = load_orders(csv_bytes, "excel_id_export.csv")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.row_count, 2)
        self.assertEqual(result.column_count, 14)
        self.assertEqual(result.columns[0], "order_id")

    def test_size_limit_enforcement_and_empty_file(self) -> None:
        oversized = b"a" * (MAX_FILE_SIZE_BYTES + 1)
        res_big = load_orders(oversized, "too_big.csv")
        self.assertFalse(res_big.is_valid)
        assert res_big.error is not None
        self.assertIn("20 MB", res_big.error)

        res_empty = load_orders(b"", "empty.csv")
        self.assertFalse(res_empty.is_valid)
        assert res_empty.error is not None
        self.assertIn("empty", res_empty.error.lower())

    def test_unsupported_extension_and_corrupt_xlsx(self) -> None:
        res_txt = load_orders(b"order_id\n1\n", "orders.txt")
        self.assertFalse(res_txt.is_valid)
        assert res_txt.error is not None
        self.assertIn(".csv or .xlsx", res_txt.error)

        res_corrupt = load_orders(b"not-a-valid-zip-xlsx", "corrupt.xlsx")
        self.assertFalse(res_corrupt.is_valid)
        assert res_corrupt.error is not None
        self.assertIn(".xlsx", res_corrupt.error)

    def test_header_only_csv_returns_zero_rows_with_warning(self) -> None:
        csv_bytes = _rows_to_csv_bytes(REQUIRED_ORDER_COLUMNS, [])

        result = load_orders(csv_bytes, "headers_only.csv")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.row_count, 0)
        self.assertEqual(result.column_count, len(REQUIRED_ORDER_COLUMNS))
        self.assertTrue(any("0 data rows" in w for w in result.warnings))

    def test_extra_columns_and_duplicate_headers_preserved(self) -> None:
        headers = [*ORDER_COLUMNS_WITH_OPTIONAL, "order_id", "notes"]
        base = [_sample_order_row(1)[col] for col in ORDER_COLUMNS_WITH_OPTIONAL]
        row = [*base, "DUP-COL-VAL", "Catatan kurir"]
        csv_bytes = _rows_to_csv_bytes(headers, [row])

        result = load_orders(csv_bytes, "extra_and_dup.csv")

        self.assertTrue(result.is_valid)
        self.assertEqual(result.column_count, 16)
        self.assertIn("notes", result.extra_columns)
        self.assertTrue(any("Duplicate column header" in w for w in result.warnings))
        assert result.df is not None
        self.assertEqual(len(result.df.columns), len(set(result.df.columns)))
        self.assertEqual(result.df.loc[2, "notes"], "Catatan kurir")


if __name__ == "__main__":
    unittest.main()
