# OrderOps — E-commerce Order Validation & Reconciliation Tool

OrderOps is a web app that audits e-commerce order data the way a meticulous operations admin would — except it checks **thousands of orders in seconds**, flags every problem it finds, and cross-checks orders against payment records to show exactly **where the money doesn't add up**.

Built with **Python · Streamlit · pandas · DuckDB (SQL) · openpyxl**, with a 63-test pytest suite.

**Live Demo: [orderops-tool.streamlit.app](https://orderops-tool.streamlit.app/)** — open it and click **Try with sample data + payments** to see the full audit instantly, no files needed.

![OrderOps validation dashboard](docs/dashboard.png)

*Validation dashboard on the sample data: 1,000 orders audited, 194 flagged (19.4%), with the full per-rule breakdown.*

## The Problem

Online sellers export hundreds or thousands of orders into spreadsheets. Hidden inside those files are errors that quietly leak money:

- Order totals that don't match the actual price math
- Duplicate orders recorded twice
- Orders marked "delivered" whose payment was cancelled
- Orders marked "paid" with **no payment ever received**
- Payments that arrived with **no matching order**

Checking this by hand takes hours and still misses rows. OrderOps automates the audit.

## What It Does

1. **Upload** an orders file (CSV/XLSX, required) and a payments file (optional). Missing required columns are reported by name in plain language — no tracebacks.
2. **Validation (10 business rules, R01–R10)** — every order is checked and *flagged, never silently modified*. Original values and original spreadsheet row numbers are always preserved.
3. **Reconciliation (DuckDB SQL)** — orders are joined against payments with real SQL. Only `success` payments count as money in, with a Rp1 tolerance. Results fall into four groups: **matched · amount_mismatch · paid_no_record · orphan_payment**, each with its Rupiah total.
4. **Insights (DuckDB SQL)** — revenue by channel, orders by status, revenue by day, top 10 products, and flagged-order percentage per channel, shown as metric cards and charts.
5. **Excel report** — one download produces a 4-sheet workbook: `validated_orders`, `issues_report` (one row per issue, with the original file row number — audit-ready), `reconciliation`, and `summary`.
6. **Built-in sample data** — "Try with sample data + payments" loads a deterministic 1,000-order dataset with deliberately planted problems, so anyone can see the full audit in one click.

## Case Study — Sample Dataset Results (verified)

The bundled sample (1,000 orders + 920 payments, generated with seed 42) was audited by the app, and every number below was **independently recomputed from the raw CSV files** — they match exactly.

| Metric | Result |
|---|---|
| Total orders | 1,000 |
| Total order value | **Rp349,292,000** |
| Clean orders | 806 |
| Flagged orders | **194 (19.4%)** |
| Matched payments | 748 orders · Rp270,895,000 |
| Amount mismatches | 20 orders · Rp235,000 total difference |
| Paid but no payment record | 30 orders · Rp8,235,000 at risk |
| Orphan payments (money in, no order) | 15 payments · Rp2,903,000 |

Issues found per rule — exactly the planted targets: R01 ×25 · R02 ×40 · R03 ×15 · R04 ×12 · R05 ×15 · R06 ×20 · R07 ×25 · R08 ×20 · R09 ×12 · R10 ×10.

![Payment reconciliation results](docs/reconciliation.png)

*Payment reconciliation: 748 matched, 20 amount mismatches, 30 paid-but-unrecorded orders, 15 orphan payments — each with its Rupiah total.*

## Validation Rules

| Rule | Severity | What it catches |
|---|---|---|
| R01 | High | Duplicate `order_id` (every occurrence after the first) |
| R02 | High | `total_amount` ≠ `quantity × unit_price − discount + shipping` (Rp1 tolerance); records the expected total |
| R03 | High | Quantity missing, not a whole number, or ≤ 0 |
| R04 | Medium | Negative price/shipping/discount, or discount larger than the item subtotal |
| R05 | Medium | Order date unparseable or in the future; adds a standardized `order_date_clean` |
| R06 | Medium | Invalid Indonesian phone (landlines are flagged, never rewritten) or malformed email |
| R07 | High | Contradictory order/payment status pairs (5 patterns) — `delivered + cod_pending` is explicitly valid |
| R08 | High | Empty cell in any required column |
| R09 | Medium | Status/channel value outside the allowed vocabulary |
| R10 | Low | Suspicious duplicate: same phone + product + total + date under a different `order_id` |

## Tech Highlights

- **DuckDB SQL** (not pandas merges) for reconciliation and insights — the same skill used in real data-operations work.
- **Flag-don't-mutate** design: the app adds audit columns (`expected_total`, `validation_status`, `issue_count`, `issues_summary`) and never rewrites the seller's data.
- **Deterministic sample generator** (`generate_sample_data.py`, seed 42) — byte-identical output on every run, so the case-study numbers above are reproducible by anyone.
- **63 automated tests** covering the loader, all 10 rules, reconciliation, insights, the Excel report, and the sample dataset.

## Run It Locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Then click **"Try with sample data + payments"** — no files needed.

## Project Structure

```text
orderops/
├── app.py                    # Streamlit UI: upload, dashboard, reconciliation, insights, download
├── ops/
│   ├── loader.py             # File loading + required-column checks
│   ├── validator.py          # Business rules R01–R10
│   ├── reconcile.py          # DuckDB SQL reconciliation (orders vs payments)
│   ├── insights.py           # DuckDB SQL aggregations
│   └── report.py             # 4-sheet Excel export (openpyxl)
├── generate_sample_data.py   # Deterministic sample generator (seed 42)
├── sample_data/              # 1,000 orders + 920 payments with planted issues
└── tests/                    # 63 pytest tests
```

---

*Portfolio project by Enggar Fahmy Al-Hikam — built to demonstrate data validation, SQL-based reconciliation, and data-quality reporting for Data Operations work.*
