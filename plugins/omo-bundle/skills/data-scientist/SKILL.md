---
name: data-scientist
description: "Analyzes CSV, JSON, NDJSON, Parquet, and SQLite datasets using standalone MIT `agy-omo query` (`duckdb` CLI or `uv run --with duckdb`), Polars, and Matplotlib. Use for profiling, joins, aggregations, time series, anomaly checks, data cleaning, and reproducible plots."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Data Scientist (`agy-omo query` + DuckDB / Polars / Python)

Perform fast, reproducible, verifiable data analysis on local tabular and semi-structured files using `agy-omo query` (backed by local `duckdb` or automatic `uv run --with duckdb`) and Python (`polars`, `duckdb`, `matplotlib`).

## 1. Environment Check

Check available local engines before writing analysis scripts:

```bash
agy-omo query --doctor
```

- `backend: "duckdb"` uses the native `duckdb` CLI directly.
- `backend: "uv-duckdb"` executes via `uv run --with duckdb` with zero global pip pollution.
- If neither is installed, follow the platform install hint printed by `--doctor` (`brew install duckdb`, `winget install DuckDB.cli`, or `uv`).

## 2. Fast SQL Exploration with `agy-omo query`

When a data file is passed as the first argument, `agy-omo query` automatically binds it as a temporary view named `data` (works on `.csv`, `.tsv`, `.parquet`, `.json`, `.ndjson`):

```bash
# Quick preview (first 20 rows)
agy-omo query metrics.parquet

# Schema & summary statistics
agy-omo query events.csv "SUMMARIZE SELECT * FROM data;"

# Grouped aggregation in JSON or CSV format
agy-omo query --format json sales.parquet \
  "SELECT region, COUNT(*) AS n, ROUND(SUM(amount), 2) AS total FROM data GROUP BY 1 ORDER BY total DESC;"

# Run a multi-table SQL file directly
agy-omo query analysis.sql --format table
```

## 3. Multi-Step Analysis & Plotting (`uv run`)

For joins across large datasets, statistical tests, or publication-ready charts, run self-contained scripts via `uv run` so dependencies remain isolated and reproducible:

```bash
uv run --with duckdb --with polars --with matplotlib python scratch/analyze.py
```

### Analytical Rigor Checklist
1. **Inspect before assuming**: Always check row count, column types, null/NaN rates, duplicate keys, timezone offsets, and min/max bounds (`SUMMARIZE`, `COUNT(*)`, `COUNT(DISTINCT key)`).
2. **Guard every join**: Verify key cardinality (`1:1`, `1:N`, `N:M`) before and after joining; explicitly report row-count delta so silent fan-out or dropped rows never corrupt totals.
3. **Avoid silent coercion**: Check mixed date formats, stringified numbers, currency symbols, and sentinel values (`-1`, `0`, `"N/A"`, `1970-01-01`).
4. **Report uncertainty and denominators**: Pair every percentage or mean with its exact sample size (`n`), median/IQR or p50/p95/p99 for skewed distributions, and filter criteria.
5. **Reproducible outputs**: Save intermediate scripts and charts cleanly; inspect generated charts visually via `multimodal-looker` when verifying readability, axis labels, and legends.
6. **Never fabricate numbers**: Every statistic in your final answer must come verbatim from an observed query or script output.
