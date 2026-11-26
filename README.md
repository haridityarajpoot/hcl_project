# COVID-19 / Disease Trend Analysis

> **End-to-End Healthcare Analytics Pipeline — Python · Oracle SQL · Power BI**

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](https://python.org)
[![Oracle](https://img.shields.io/badge/Oracle-19c%2B-red)](https://oracle.com)
[![Power BI](https://img.shields.io/badge/Power%20BI-Desktop-yellow)](https://powerbi.microsoft.com)

---

## 🎯 Overview

This repository delivers an **end-to-end COVID-19 trend analysis pipeline** covering:

| Layer | Technology | Purpose |
|---|---|---|
| Ingestion | Python (`requests`, `pandas`) | Download & ingest OWID daily CSV (with offline synthetic fallback) |
| Cleaning | Python (`pandas`, `numpy`) | Duplicate coalescing, negative-correction clipping/detection, gap filling, cumulative recomputation |
| Moving Averages & Rollups | Python + Oracle Window Functions | 7-day & 14-day rolling averages, ISO-weekly rollups, WoW growth, rate KPIs |
| Cross-Validation | Python | Automatic reconciliation against OWID `OWID_WRL` & country totals |
| Data Warehouse | Oracle 19c+ (Star Schema) | Dimensional model (`DIM_DATE`, `DIM_LOCATION`, `DIM_DATA_SOURCE`, `FCT_DAILY_EPIDEMIOLOGY`) |
| ETL Automation | Oracle PL/SQL + `DBMS_SCHEDULER` | `PKG_COVID_ETL` package + nightly job at 06:00 UTC |
| Analytics | Oracle SQL + Materialized Views | 8 business intelligence queries using `OVER()` window functions |
| Visualization | Matplotlib/Seaborn + Power BI Spec | 15 generated PNG charts + 7-page Power BI specification & DAX measures |

---

## 📁 Project Structure

```
covid19-trend-analysis/
├── data/
│   ├── raw/
│   │   └── owid-covid-data.csv               # Raw OWID source (429,435 rows × 67 cols)
│   └── processed/
│       ├── covid19_cleaned_enriched.csv      # 393,903 daily clean rows × 44 cols
│       ├── covid19_weekly_summary.csv        # 56,477 ISO-weekly rollup rows
│       ├── covid19_summary_report.xlsx       # Country totals, CV, DQ, weekly key countries
│       └── by_continent/                     # Per-continent cleaned CSV slices
├── python/
│   ├── covid19_cleaning_pipeline.py          # Main pipeline (ingest, DQ, MA, CV, charts)
│   └── oracle_db_loader.py                   # Oracle bulk loader (cx_Oracle)
├── sql/
│   ├── 01_ddl_schema.sql                     # Star schema DDL + MV + views
│   ├── 02_load_dim_date.sql                  # Date dimension population (2019–2030)
│   ├── 03_etl_load_transform.sql             # Staging → Fact ETL
│   ├── 04_analytical_queries.sql             # 8 window-function business queries
│   └── 05_stored_procedures.sql              # PKG_COVID_ETL + DBMS_SCHEDULER
├── powerbi/
│   └── dashboard_spec.md                     # 7-page layout + all DAX measures
├── docs/
│   └── problem_statement_kpi.md              # Problem statement + KPI catalogue
├── reports/
│   ├── data_quality_report.md                # Full DQ audit & findings
│   ├── data_quality_report.csv               # Automated DQ rule summary
│   ├── cross_validation_report.csv           # Source reconciliation table
│   ├── insights_summary.md                   # Verified findings & recommendations
│   └── charts/                               # 13 country charts + comparison line + heatmap
├── requirements.txt
└── README.md
```

---

## 🚀 Quick Start

### Step 1 — Python Setup & Pipeline Execution

```bash
cd covid19-trend-analysis
pip install -r requirements.txt
python python/covid19_cleaning_pipeline.py
```

### Step 1b — Launch Interactive Web Dashboard (SQLite + Plotly)

```bash
python python/dashboard_app.py --port 8050
```

Opens an interactive dashboard at `http://127.0.0.1:8050/` featuring a global choropleth map, continent drill-down, daily/weekly 7-day moving average & cumulative SQL window-function charts, multi-country comparisons, 1k→100k milestones, and DQ/source reconciliation tables.

Verified outputs generated:
- `data/processed/covid19_cleaned_enriched.csv` (393,903 rows, 237 countries, `2020-01-01` → `2024-08-14`)
- `data/processed/covid19_weekly_summary.csv` (56,477 weekly rows)
- `data/processed/covid19_summary_report.xlsx` (4 summary sheets)
- `data/processed/by_continent/*.csv` (6 continent CSVs)
- `reports/data_quality_report.csv` & `reports/cross_validation_report.csv`
- `reports/charts/` (13 individual country 3-panel PNGs + `comparison_7day_ma_per_100k.png` + `heatmap_country_comparison.png`)

### Step 2 — Oracle Database Setup

```sql
CREATE USER covid_dw IDENTIFIED BY your_password;
GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW,
      CREATE SEQUENCE, CREATE PROCEDURE, CREATE MATERIALIZED VIEW,
      CREATE JOB TO covid_dw;
GRANT UNLIMITED TABLESPACE TO covid_dw;
```

```bash
sqlplus covid_dw/your_password@ORCLPDB1 @sql/01_ddl_schema.sql
sqlplus covid_dw/your_password@ORCLPDB1 @sql/02_load_dim_date.sql
sqlplus covid_dw/your_password@ORCLPDB1 @sql/05_stored_procedures.sql
```

### Step 3 — Load Data to Oracle

```bash
set COVID_DB_USER=covid_dw
set COVID_DB_PASSWORD=your_password
set COVID_DB_DSN=localhost:1521/ORCLPDB1

python python/oracle_db_loader.py
```

### Step 4 — Power BI Dashboard

1. Open Power BI Desktop on Windows.
2. **Get Data → Oracle Database** (`localhost:1521/ORCLPDB1`) **or** import `data/processed/covid19_cleaned_enriched.csv` directly for offline mode.
3. Configure star-schema relationships and copy the DAX measures and 7-page layout from `powerbi/dashboard_spec.md`.

---

## 🛡️ Data Quality Rules Enforced

| Rule ID | Check | Observed Result (OWID Run) |
|---|---|---|
| `AGG-01` | Exclude `OWID_*` pseudo-locations | 34,124 rows excluded |
| `DQ-01` | Coalesce duplicate `(iso_code, date)` rows | 1,408 rows coalesced (`TLS`, `FRO`) |
| `DQ-02` | Clip negative daily counts to 0 | 0 raw negatives (handled if present) |
| `DQ-03` | Detect cumulative downward revisions | 19 case drops (`-68,274`) & 12 death drops (`-3,962`) flagged |
| `DQ-04A/B` | Fill calendar gaps & null daily counts | 0 calendar gaps; 5,506 null `new_cases` zero-filled |
| `DQ-05` | Valid ISO-3 code | 0 invalid rows |
| `DQ-06` | Population > 0 | 100.0% valid |

---

## 📦 Requirements

```
pandas>=2.0
numpy>=1.24
requests>=2.28
matplotlib>=3.7
seaborn>=0.12
openpyxl>=3.1
cx_Oracle>=8.3
python-dotenv>=1.0
```
