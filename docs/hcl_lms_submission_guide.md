# HCL Training LMS Submission Guide

This checklist maps every required project deliverable to the files in this repository and outlines final steps for **Power BI (`.pbix`)**, **GitHub push**, and **demo video** submission.

---

## 1. Deliverable Mapping Checklist

| LMS Requirement | Status | Location in Repository |
|---|---|---|
| **Problem statement and KPI definitions** | Complete | [docs/problem_statement_kpi.md](problem_statement_kpi.md) |
| **ER or star-schema diagram** | Complete | [docs/er_star_schema.md](er_star_schema.md) & [reports/charts/er_star_schema.png](../reports/charts/er_star_schema.png) |
| **Python cleaning script / notebook** | Complete (verified) | [python/covid19_cleaning_pipeline.py](../python/covid19_cleaning_pipeline.py), [python/covid19_analysis_notebook.ipynb](../python/covid19_analysis_notebook.ipynb), [python/dashboard_app.py](../python/dashboard_app.py) |
| **Oracle SQL scripts (DDL, load, queries, views)** | Complete | [sql/01_ddl_schema.sql](../sql/01_ddl_schema.sql) → [sql/05_stored_procedures.sql](../sql/05_stored_procedures.sql) |
| **Interactive Trend & Map Dashboard** | Live Web App + `.pbix` Spec | Run `python python/dashboard_app.py` (`http://127.0.0.1:8050/`) + [powerbi/dashboard_spec.md](../powerbi/dashboard_spec.md) |
| **Data-quality report + source cross-check** | Complete (verified) | [reports/data_quality_report.md](../reports/data_quality_report.md), [reports/data_quality_report.csv](../reports/data_quality_report.csv), [reports/cross_validation_report.csv](../reports/cross_validation_report.csv) |
| **Insights summary** | Complete (verified) | [reports/insights_summary.md](../reports/insights_summary.md) |
| **README** | Complete | [README.md](../README.md) |
| **GitHub repository** | Ready to push | `.gitignore` configured (excludes >50 MB CSVs so `git push` succeeds cleanly) |
| **Demo video** | Script ready below | Record 2–3 min screen walkthrough using Win+G / OBS |

---

## 2. Create the `.pbix` File in Power BI Desktop (5 Minutes)

Because `.pbix` is a desktop-authored binary format and Power BI Desktop is not pre-installed on this machine:
1. Open **Power BI Desktop** on Windows.
2. Click **Get Data → Text/CSV** and select `data/processed/covid19_cleaned_enriched.csv` (or **Oracle Database** if connected to Oracle XE/19c).
3. Copy the DAX measures from [powerbi/dashboard_spec.md](../powerbi/dashboard_spec.md) (`[7-Day MA New Cases]`, `[Cumulative Cases]`, `[Case Fatality Rate %]`, `[WoW Growth % Cases]`, `[Cases per 100k]`).
4. Add:
   - **Filled Map / Choropleth**: Location = `iso_code` or `location`, Color = `Cases per 100k`
   - **Line and Clustered Column Chart**: X-axis = `date` (Year → Quarter → Month → Day drill-down), Column = `new_cases`, Line = `ma7_new_cases`
   - **Slicers**: `continent`, `location`, `date`
5. Save as `powerbi/covid19_trend_dashboard.pbix`.

---

## 3. Push to GitHub

From `covid19-trend-analysis/`:
```bash
git status
git remote add origin https://github.com/<your-username>/covid19-trend-analysis.git
git branch -M main
git push -u origin main
```

---

## 4. 3-Minute Demo Video Script (for HCL LMS Upload)

| Time | What to Show on Screen | Key Talking Points |
|---|---|---|
| **0:00 – 0:30** | [README.md](../README.md) & [er_star_schema.png](../reports/charts/er_star_schema.png) | Introduce the Healthcare domain problem statement, KPIs, and star-schema warehouse (`DIM_DATE`, `DIM_LOCATION`, `DIM_DATA_SOURCE`, `FCT_DAILY_EPIDEMIOLOGY`). |
| **0:30 – 1:10** | [covid19_cleaning_pipeline.py](../python/covid19_cleaning_pipeline.py) + terminal run + [data_quality_report.md](../reports/data_quality_report.md) | Explain handling `429,435` OWID rows → `393,903` clean rows: removing `34,124` `OWID_*` aggregates, coalescing `1,408` duplicates, handling `19` case & `12` death downward revisions, `0.0000%` global case variance vs `OWID_WRL`. |
| **1:10 – 1:50** | [01_ddl_schema.sql](../sql/01_ddl_schema.sql) & [04_analytical_queries.sql](../sql/04_analytical_queries.sql) | Highlight `MV_7DAY_MOVING_AVG` and window functions: `AVG() OVER (ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`, `SUM() OVER (ROWS UNBOUNDED PRECEDING)`, `RANK() OVER`, and 1k→100k milestone query. |
| **1:50 – 2:45** | Live Dashboard (`http://127.0.0.1:8050/`) or Power BI `.pbix` | Demo the Choropleth world map click, Continent→Country drill-down, Daily vs Weekly toggle showing 7-day MA smoothing over Sunday batch spikes, and multi-country comparison chart. |
| **2:45 – 3:00** | [insights_summary.md](../reports/insights_summary.md) | Summarize top 3 countries (`31.95%` global share), global mortality peak (`14,811/day`), and vaccination vs CFR correlation (`r = -0.435`). |
