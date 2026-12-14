#!/usr/bin/env python3
"""
COVID-19 Trend Analysis — Interactive Local Web Dashboard
=========================================================
File     : dashboard_app.py
Purpose  : Loads cleaned COVID-19 data into a SQLite star-schema database,
           executes live SQL window-function queries (7-day MA, cumulative
           running sums, continent/country ranks, 1k->100k milestones), and
           serves an interactive Plotly.js dashboard (world choropleth map,
           trends, country comparisons, slicers, drill-down, DQ audit).
Usage    : python python/dashboard_app.py [--port 8050] [--no-browser]
"""

import argparse
import json
import logging
import math
import sqlite3
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd
import plotly.offline as po

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_PROC = BASE_DIR / "data" / "processed"
REPORTS_DIR = BASE_DIR / "reports"

DAILY_CSV = DATA_PROC / "covid19_cleaned_enriched.csv"
WEEKLY_CSV = DATA_PROC / "covid19_weekly_summary.csv"
DQ_CSV = REPORTS_DIR / "data_quality_report.csv"
CV_CSV = REPORTS_DIR / "cross_validation_report.csv"
DB_PATH = DATA_PROC / "covid19_analytics.db"

PLOTLY_JS_BYTES = po.get_plotlyjs().encode("utf-8")
DB_LOCK = threading.Lock()


def ensure_sqlite_db() -> Path:
    """Build or reuse indexed SQLite star-schema database from cleaned CSVs."""
    if not DAILY_CSV.exists():
        raise FileNotFoundError(
            f"Cleaned dataset missing: {DAILY_CSV}. Run covid19_cleaning_pipeline.py first."
        )

    rebuild = not DB_PATH.exists() or (
        DB_PATH.stat().st_mtime < DAILY_CSV.stat().st_mtime
    )
    if not rebuild:
        log.info("Using existing SQLite warehouse: %s", DB_PATH)
        return DB_PATH

    log.info("Building indexed SQLite warehouse at %s ...", DB_PATH)
    df_daily = pd.read_csv(
        DAILY_CSV,
        usecols=[
            "date", "iso_code", "continent", "location",
            "new_cases", "new_deaths", "new_tests", "new_vaccinations",
            "population", "total_cases_clean", "total_deaths_clean",
            "ma7_new_cases", "ma14_new_cases", "ma7_new_deaths",
            "wow_growth_pct", "cases_per_100k", "deaths_per_100k",
            "cfr_pct", "positivity_rate_pct", "vax_coverage_pct",
            "day_filled_flag", "cum_neg_revision_flag",
        ],
        low_memory=False,
    )

    dim_location = (
        df_daily.sort_values("date")
        .groupby("iso_code", as_index=False)
        .agg({
            "location": "last",
            "continent": "last",
            "population": "max",
        })
    )

    if DB_PATH.exists():
        DB_PATH.unlink()

    with sqlite3.connect(DB_PATH) as conn:
        dim_location.to_sql("dim_location", conn, index=False, if_exists="replace")
        df_daily.to_sql("fct_daily_epidemiology", conn, index=False, if_exists="replace")

        if WEEKLY_CSV.exists():
            df_weekly = pd.read_csv(WEEKLY_CSV, low_memory=False)
            df_weekly.to_sql("fct_weekly_summary", conn, index=False, if_exists="replace")
            conn.execute(
                "CREATE INDEX idx_wk_iso_dt ON fct_weekly_summary(iso_code, week_start)"
            )
            conn.execute(
                "CREATE INDEX idx_wk_cont_dt ON fct_weekly_summary(continent, week_start)"
            )

        conn.execute("CREATE UNIQUE INDEX idx_loc_iso ON dim_location(iso_code)")
        conn.execute(
            "CREATE INDEX idx_fct_iso_dt ON fct_daily_epidemiology(iso_code, date)"
        )
        conn.execute(
            "CREATE INDEX idx_fct_dt_iso ON fct_daily_epidemiology(date, iso_code)"
        )
        conn.execute(
            "CREATE INDEX idx_fct_cont_dt ON fct_daily_epidemiology(continent, date)"
        )
        conn.commit()

    log.info("SQLite warehouse built (%d daily rows).", len(df_daily))
    return DB_PATH


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def query_meta() -> dict:
    """Return filter metadata, DQ rows, and source cross-validation table."""
    with DB_LOCK, get_conn() as conn:
        bounds = conn.execute(
            "SELECT MIN(date) AS min_date, MAX(date) AS max_date FROM fct_daily_epidemiology"
        ).fetchone()
        locs = conn.execute(
            """
            SELECT iso_code, location, continent, population
            FROM dim_location
            ORDER BY location
            """
        ).fetchall()

    dq_rows = pd.read_csv(DQ_CSV).to_dict("records") if DQ_CSV.exists() else []
    cv_rows = pd.read_csv(CV_CSV).to_dict("records") if CV_CSV.exists() else []

    return {
        "min_date": bounds["min_date"],
        "max_date": bounds["max_date"],
        "locations": [dict(r) for r in locs],
        "continents": sorted({r["continent"] for r in locs if r["continent"]}),
        "dq_report": dq_rows,
        "cross_validation": cv_rows,
    }


def query_dashboard(params: dict) -> dict:
    """Execute SQLite window-function queries for all dashboard widgets."""
    continent = params.get("continent", "ALL") or "ALL"
    focus_country = params.get("focus_country", "GLOBAL") or "GLOBAL"
    start_date = params.get("start_date", "2020-01-01")
    end_date = params.get("end_date", "2024-08-14")
    granularity = params.get("granularity", "daily")
    comp_raw = params.get("countries", "USA,IND,BRA,GBR,DEU,FRA,ITA,JPN")
    comp_codes = [c.strip().upper() for c in comp_raw.split(",") if c.strip()][:12]
    if not comp_codes:
        comp_codes = ["USA", "IND", "BRA", "GBR"]

    scope_clause = ""
    scope_args: list = []
    if continent != "ALL":
        scope_clause = " AND continent = ?"
        scope_args.append(continent)

    # 1. Trend series with SQL Window Functions (7-day MA + 14-day MA + running cumulative sum)
    if focus_country != "GLOBAL":
        trend_sql = """
        WITH base AS (
            SELECT
                date,
                SUM(new_cases) AS raw_cases,
                SUM(new_deaths) AS raw_deaths,
                SUM(new_tests) AS raw_tests
            FROM fct_daily_epidemiology
            WHERE iso_code = ? AND date <= ?
            GROUP BY date
        ),
        wf AS (
            SELECT
                date,
                raw_cases,
                raw_deaths,
                ROUND(AVG(raw_cases) OVER (
                    ORDER BY date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ), 2) AS ma7_cases,
                ROUND(AVG(raw_cases) OVER (
                    ORDER BY date ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                ), 2) AS ma14_cases,
                ROUND(AVG(raw_deaths) OVER (
                    ORDER BY date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ), 2) AS ma7_deaths,
                SUM(raw_cases) OVER (
                    ORDER BY date ROWS UNBOUNDED PRECEDING
                ) AS cum_cases,
                SUM(raw_deaths) OVER (
                    ORDER BY date ROWS UNBOUNDED PRECEDING
                ) AS cum_deaths
            FROM base
        )
        SELECT * FROM wf
        WHERE date >= ? AND date <= ?
        ORDER BY date
        """
        trend_args = [focus_country, end_date, start_date, end_date]
    else:
        trend_sql = f"""
        WITH base AS (
            SELECT
                date,
                SUM(new_cases) AS raw_cases,
                SUM(new_deaths) AS raw_deaths,
                SUM(new_tests) AS raw_tests
            FROM fct_daily_epidemiology
            WHERE date <= ? {scope_clause}
            GROUP BY date
        ),
        wf AS (
            SELECT
                date,
                raw_cases,
                raw_deaths,
                ROUND(AVG(raw_cases) OVER (
                    ORDER BY date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ), 2) AS ma7_cases,
                ROUND(AVG(raw_cases) OVER (
                    ORDER BY date ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                ), 2) AS ma14_cases,
                ROUND(AVG(raw_deaths) OVER (
                    ORDER BY date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
                ), 2) AS ma7_deaths,
                SUM(raw_cases) OVER (
                    ORDER BY date ROWS UNBOUNDED PRECEDING
                ) AS cum_cases,
                SUM(raw_deaths) OVER (
                    ORDER BY date ROWS UNBOUNDED PRECEDING
                ) AS cum_deaths
            FROM base
        )
        SELECT * FROM wf
        WHERE date >= ? AND date <= ?
        ORDER BY date
        """
        trend_args = [end_date, *scope_args, start_date, end_date]

    # 2. Country summary & map metrics (within [start_date, end_date] + cumulative up to end_date)
    country_summary_sql = f"""
    WITH period_agg AS (
        SELECT
            iso_code,
            SUM(new_cases) AS period_cases,
            SUM(new_deaths) AS period_deaths,
            MAX(ma7_new_cases) AS peak_ma7_cases,
            AVG(CASE WHEN date >= date(?, '-6 days') THEN new_cases END) AS end_ma7_cases
        FROM fct_daily_epidemiology
        WHERE date BETWEEN ? AND ? {scope_clause}
        GROUP BY iso_code
    ),
    cum_agg AS (
        SELECT
            iso_code,
            SUM(new_cases) AS cum_cases,
            SUM(new_deaths) AS cum_deaths,
            MAX(vax_coverage_pct) AS peak_vax_pct
        FROM fct_daily_epidemiology
        WHERE date <= ? {scope_clause}
        GROUP BY iso_code
    )
    SELECT
        l.iso_code,
        l.location,
        l.continent,
        l.population,
        ROUND(COALESCE(p.period_cases, 0), 0) AS period_cases,
        ROUND(COALESCE(p.period_deaths, 0), 0) AS period_deaths,
        ROUND(COALESCE(c.cum_cases, 0), 0) AS cum_cases,
        ROUND(COALESCE(c.cum_deaths, 0), 0) AS cum_deaths,
        ROUND(CASE WHEN COALESCE(l.population, 0) > 0
            THEN COALESCE(p.period_cases, 0) / l.population * 100000.0 ELSE 0 END, 2) AS period_cases_per_100k,
        ROUND(CASE WHEN COALESCE(l.population, 0) > 0
            THEN COALESCE(c.cum_cases, 0) / l.population * 100000.0 ELSE 0 END, 2) AS cum_cases_per_100k,
        ROUND(CASE WHEN COALESCE(c.cum_cases, 0) > 0
            THEN c.cum_deaths * 100.0 / c.cum_cases ELSE 0 END, 2) AS cfr_pct,
        ROUND(COALESCE(p.peak_ma7_cases, 0), 1) AS peak_ma7_cases,
        ROUND(CASE WHEN COALESCE(l.population, 0) > 0
            THEN COALESCE(p.peak_ma7_cases, 0) / l.population * 100000.0 ELSE 0 END, 2) AS peak_ma7_per_100k,
        ROUND(c.peak_vax_pct, 2) AS vax_coverage_pct,
        RANK() OVER (ORDER BY COALESCE(p.period_cases, 0) DESC) AS rank_period_cases
    FROM dim_location l
    JOIN cum_agg c ON c.iso_code = l.iso_code
    LEFT JOIN period_agg p ON p.iso_code = l.iso_code
    ORDER BY cum_cases DESC
    """
    country_summary_args = [
        end_date, start_date, end_date, *scope_args,
        end_date, *scope_args,
    ]

    # 3. Continent drill-down rollup
    continent_sql = """
    SELECT
        l.continent,
        COUNT(DISTINCT l.iso_code) AS country_count,
        ROUND(SUM(f.new_cases), 0) AS period_cases,
        ROUND(SUM(f.new_deaths), 0) AS period_deaths,
        ROUND(CASE WHEN SUM(f.new_cases) > 0
            THEN SUM(f.new_deaths) * 100.0 / SUM(f.new_cases) ELSE 0 END, 2) AS period_cfr_pct,
        ROUND(SUM(f.new_cases) * 100000.0 / NULLIF(SUM(DISTINCT l.population), 0), 2) AS cases_per_100k
    FROM fct_daily_epidemiology f
    JOIN dim_location l ON l.iso_code = f.iso_code
    WHERE f.date BETWEEN ? AND ?
    GROUP BY l.continent
    ORDER BY period_cases DESC
    """
    # Note: SUM(DISTINCT l.population) could collide if two countries have identical population; compute safely in subquery:
    continent_sql = """
    WITH country_period AS (
        SELECT
            l.iso_code,
            l.continent,
            l.population,
            SUM(f.new_cases) AS cases,
            SUM(f.new_deaths) AS deaths
        FROM fct_daily_epidemiology f
        JOIN dim_location l ON l.iso_code = f.iso_code
        WHERE f.date BETWEEN ? AND ?
        GROUP BY l.iso_code, l.continent, l.population
    )
    SELECT
        continent,
        COUNT(*) AS country_count,
        ROUND(SUM(cases), 0) AS period_cases,
        ROUND(SUM(deaths), 0) AS period_deaths,
        ROUND(CASE WHEN SUM(cases) > 0 THEN SUM(deaths) * 100.0 / SUM(cases) ELSE 0 END, 2) AS period_cfr_pct,
        ROUND(SUM(cases) * 100000.0 / NULLIF(SUM(population), 0), 2) AS cases_per_100k
    FROM country_period
    GROUP BY continent
    ORDER BY period_cases DESC
    """

    # 4. Comparison countries (SQLite window function for 7-day MA per 100k or weekly rollup)
    placeholders = ",".join("?" for _ in comp_codes)
    if granularity == "weekly":
        comp_sql = f"""
        SELECT
            w.iso_code,
            w.location,
            w.week_start AS date,
            ROUND(w.avg_7d_ma_cases * 100000.0 / NULLIF(w.population, 0), 2) AS ma7_per_100k,
            ROUND(w.avg_7d_ma_cases, 2) AS ma7_cases,
            ROUND(w.weekly_cases, 0) AS raw_cases
        FROM fct_weekly_summary w
        WHERE w.iso_code IN ({placeholders})
          AND w.week_start BETWEEN ? AND ?
        ORDER BY w.iso_code, w.week_start
        """
        comp_args = [*comp_codes, start_date, end_date]
    else:
        comp_sql = f"""
        SELECT
            f.iso_code,
            f.location,
            f.date,
            ROUND(f.ma7_new_cases * 100000.0 / NULLIF(f.population, 0), 2) AS ma7_per_100k,
            ROUND(f.ma7_new_cases, 2) AS ma7_cases,
            ROUND(f.new_cases, 0) AS raw_cases
        FROM fct_daily_epidemiology f
        WHERE f.iso_code IN ({placeholders})
          AND f.date BETWEEN ? AND ?
        ORDER BY f.iso_code, f.date
        """
        comp_args = [*comp_codes, start_date, end_date]

    # 5. Speed-of-spread milestones (1,000 -> 100,000 cases via SQL running SUM)
    milestone_sql = f"""
    WITH running AS (
        SELECT
            f.iso_code,
            f.location,
            f.continent,
            f.date,
            SUM(f.new_cases) OVER (
                PARTITION BY f.iso_code ORDER BY f.date ROWS UNBOUNDED PRECEDING
            ) AS cum_cases
        FROM fct_daily_epidemiology f
        WHERE 1=1 {scope_clause}
    )
    SELECT
        iso_code,
        location,
        continent,
        MIN(CASE WHEN cum_cases >= 1000 THEN date END) AS date_1k,
        MIN(CASE WHEN cum_cases >= 100000 THEN date END) AS date_100k,
        CAST(
            julianday(MIN(CASE WHEN cum_cases >= 100000 THEN date END))
            - julianday(MIN(CASE WHEN cum_cases >= 1000 THEN date END))
            AS INTEGER
        ) AS days_1k_to_100k
    FROM running
    GROUP BY iso_code, location, continent
    HAVING date_100k IS NOT NULL AND date_1k IS NOT NULL
    ORDER BY days_1k_to_100k ASC
    LIMIT 25
    """

    with DB_LOCK, get_conn() as conn:
        trend_rows = [dict(r) for r in conn.execute(trend_sql, trend_args).fetchall()]
        country_rows = [dict(r) for r in conn.execute(country_summary_sql, country_summary_args).fetchall()]
        continent_rows = [dict(r) for r in conn.execute(continent_sql, [start_date, end_date]).fetchall()]
        comp_rows = [dict(r) for r in conn.execute(comp_sql, comp_args).fetchall()]
        milestone_rows = [dict(r) for r in conn.execute(milestone_sql, scope_args).fetchall()]

    # Aggregate weekly trend in Python if granularity == 'weekly' (keeps SQL window values cleanly rolled up)
    if granularity == "weekly" and trend_rows:
        tdf = pd.DataFrame(trend_rows)
        tdf["week_start"] = pd.to_datetime(tdf["date"]).dt.to_period("W-SUN").apply(lambda p: p.start_time.strftime("%Y-%m-%d"))
        tdf = (
            tdf.groupby("week_start", as_index=False)
            .agg({
                "raw_cases": "sum",
                "raw_deaths": "sum",
                "ma7_cases": "mean",
                "ma14_cases": "mean",
                "ma7_deaths": "mean",
                "cum_cases": "max",
                "cum_deaths": "max",
            })
            .rename(columns={"week_start": "date"})
        )
        tdf["ma7_cases"] = tdf["ma7_cases"].round(2)
        tdf["ma14_cases"] = tdf["ma14_cases"].round(2)
        tdf["ma7_deaths"] = tdf["ma7_deaths"].round(2)
        trend_rows = tdf.to_dict("records")

    # Compute KPI summary
    if focus_country != "GLOBAL":
        match = next((c for c in country_rows if c["iso_code"] == focus_country), None)
        if match:
            kpi = {
                "scope_label": f"{match['location']} ({match['continent']})",
                "period_cases": match["period_cases"],
                "period_deaths": match["period_deaths"],
                "cum_cases": match["cum_cases"],
                "cum_deaths": match["cum_deaths"],
                "cfr_pct": match["cfr_pct"],
                "peak_ma7_cases": max((r["ma7_cases"] or 0) for r in trend_rows) if trend_rows else 0,
                "countries_count": 1,
                "vax_coverage_pct": match["vax_coverage_pct"],
            }
        else:
            kpi = {
                "scope_label": focus_country,
                "period_cases": 0, "period_deaths": 0,
                "cum_cases": 0, "cum_deaths": 0,
                "cfr_pct": 0, "peak_ma7_cases": 0,
                "countries_count": 0, "vax_coverage_pct": None,
            }
    else:
        tot_p_cases = sum(r["period_cases"] or 0 for r in country_rows)
        tot_p_deaths = sum(r["period_deaths"] or 0 for r in country_rows)
        tot_c_cases = sum(r["cum_cases"] or 0 for r in country_rows)
        tot_c_deaths = sum(r["cum_deaths"] or 0 for r in country_rows)
        vax_vals = [r["vax_coverage_pct"] for r in country_rows if r["vax_coverage_pct"] is not None]
        kpi = {
            "scope_label": "Global (All ISO-3 Countries)" if continent == "ALL" else f"Continent: {continent}",
            "period_cases": round(tot_p_cases),
            "period_deaths": round(tot_p_deaths),
            "cum_cases": round(tot_c_cases),
            "cum_deaths": round(tot_c_deaths),
            "cfr_pct": round(tot_c_deaths * 100.0 / tot_c_cases, 2) if tot_c_cases > 0 else 0.0,
            "peak_ma7_cases": round(max((r["ma7_cases"] or 0) for r in trend_rows), 1) if trend_rows else 0.0,
            "countries_count": len(country_rows),
            "vax_coverage_pct": round(sum(vax_vals) / len(vax_vals), 1) if vax_vals else None,
        }

    # Group comparison lines by iso_code
    comp_series: dict[str, dict] = {}
    for r in comp_rows:
        iso = r["iso_code"]
        if iso not in comp_series:
            comp_series[iso] = {"iso_code": iso, "location": r["location"], "dates": [], "ma7_per_100k": [], "ma7_cases": []}
        comp_series[iso]["dates"].append(r["date"])
        comp_series[iso]["ma7_per_100k"].append(r["ma7_per_100k"])
        comp_series[iso]["ma7_cases"].append(r["ma7_cases"])

    return {
        "kpi": kpi,
        "trend": trend_rows,
        "countries": country_rows,
        "continents": continent_rows,
        "comparison": list(comp_series.values()),
        "milestones": milestone_rows,
        "executed_sql": trend_sql.strip(),
    }


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>COVID-19 Trend Analysis — Interactive Analytics Dashboard</title>
<script src="/plotly.min.js"></script>
<style>
  :root {
    --bg: #0f172a;
    --surface: #1e293b;
    --surface-2: #273449;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-2: #818cf8;
    --danger: #f87171;
    --success: #34d399;
    --warn: #fbbf24;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  header {
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
    border-bottom: 1px solid var(--border);
    padding: 16px 24px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }
  header h1 { font-size: 1.3rem; font-weight: 700; letter-spacing: -0.01em; }
  header p { font-size: 0.85rem; color: var(--muted); }
  .badge {
    background: rgba(56, 189, 248, 0.14);
    color: var(--accent);
    border: 1px solid rgba(56, 189, 248, 0.35);
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
  }
  .container { max-width: 1440px; margin: 0 auto; padding: 18px 24px 40px; }

  /* Slicers Bar */
  .slicers {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
    align-items: end;
  }
  .field label {
    display: block;
    font-size: 0.74rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin-bottom: 5px;
    font-weight: 600;
  }
  .field select, .field input {
    width: 100%;
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 0.86rem;
  }
  .btn-row { display: flex; gap: 8px; }
  button {
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    padding: 8px 12px;
    border-radius: 8px;
    font-size: 0.84rem;
    font-weight: 600;
    transition: background 0.15s;
  }
  button.primary {
    background: #0284c7;
    border-color: #0ea5e9;
    color: #fff;
  }
  button:hover { opacity: 0.92; }

  /* Tabs */
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 16px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 10px;
  }
  .tab-btn {
    background: transparent;
    border: 1px solid transparent;
    color: var(--muted);
    padding: 8px 14px;
    border-radius: 8px;
  }
  .tab-btn.active {
    background: var(--surface);
    border-color: var(--accent);
    color: var(--accent);
  }
  .tab-panel { display: none; }
  .tab-panel.active { display: block; }

  /* KPI Cards */
  .kpis {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }
  .kpi-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
  }
  .kpi-label { font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .kpi-val { font-size: 1.55rem; font-weight: 700; margin-top: 4px; color: var(--text); }
  .kpi-sub { font-size: 0.78rem; color: var(--accent); margin-top: 2px; }

  /* Charts Grid */
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(540px, 1fr)); gap: 16px; margin-bottom: 16px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
    margin-bottom: 16px;
  }
  .card-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 10px;
    gap: 8px;
    flex-wrap: wrap;
  }
  .card-title { font-size: 0.98rem; font-weight: 600; }
  .card-hint { font-size: 0.78rem; color: var(--muted); }
  .plot { width: 100%; height: 400px; }
  .plot-tall { width: 100%; height: 480px; }

  /* Comparison chips */
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 0.78rem;
    background: var(--bg);
    border: 1px solid var(--border);
    cursor: pointer;
    user-select: none;
  }
  .chip.selected {
    background: rgba(56, 189, 248, 0.16);
    border-color: var(--accent);
    color: var(--accent);
  }

  /* Tables */
  .table-wrap { overflow-x: auto; max-height: 440px; }
  table { width: 100%; border-collapse: collapse; font-size: 0.84rem; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  th { position: sticky; top: 0; background: var(--surface-2); color: var(--muted); font-size: 0.76rem; text-transform: uppercase; }
  tr:hover td { background: rgba(255,255,255,0.03); }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  pre.sql-box {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
    font-size: 0.8rem;
    color: #cbd5e1;
    overflow-x: auto;
  }
  .status-pill {
    font-size: 0.78rem;
    color: var(--success);
  }
  @media (max-width: 680px) {
    .grid-2 { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<header>
  <div>
    <h1>COVID-19 Disease Trend &amp; SQL Analytics Dashboard</h1>
    <p>Interactive World Map, 7-Day Moving Averages, SQL Window Functions &amp; Data Quality Audit (OWID Dataset)</p>
  </div>
  <div style="display:flex; gap:8px; align-items:center;">
    <span class="badge" id="scopeBadge">Loading...</span>
    <span class="status-pill" id="statusText">Initializing SQLite warehouse...</span>
  </div>
</header>

<div class="container">
  <!-- Slicers -->
  <div class="slicers">
    <div class="field">
      <label for="continentSelect">Continent (Drill-Down)</label>
      <select id="continentSelect"><option value="ALL">All Continents (Global)</option></select>
    </div>
    <div class="field">
      <label for="countrySelect">Focus Country</label>
      <select id="countrySelect"><option value="GLOBAL">All / Scope Total</option></select>
    </div>
    <div class="field">
      <label for="startDate">Start Date</label>
      <input type="date" id="startDate" value="2020-01-01" />
    </div>
    <div class="field">
      <label for="endDate">End Date</label>
      <input type="date" id="endDate" value="2024-08-14" />
    </div>
    <div class="field">
      <label for="granularitySelect">Time Granularity</label>
      <select id="granularitySelect">
        <option value="daily" selected>Daily + 7-Day MA</option>
        <option value="weekly">ISO Weekly Rollup</option>
      </select>
    </div>
    <div class="field">
      <label for="mapMetricSelect">World Map Metric</label>
      <select id="mapMetricSelect">
        <option value="cum_cases_per_100k" selected>Cumulative Cases / 100k</option>
        <option value="cum_cases">Cumulative Cases (Total)</option>
        <option value="cum_deaths">Cumulative Deaths (Total)</option>
        <option value="cfr_pct">Case Fatality Rate (CFR %)</option>
        <option value="vax_coverage_pct">Peak Vaccination Coverage %</option>
        <option value="peak_ma7_per_100k">Peak 7-Day MA Cases / 100k</option>
      </select>
    </div>
    <div class="btn-row">
      <button class="primary" id="applyBtn">Apply</button>
      <button id="resetBtn">Reset</button>
    </div>
  </div>

  <!-- KPI Cards -->
  <div class="kpis">
    <div class="kpi-card">
      <div class="kpi-label">Cumulative Confirmed (to End Date)</div>
      <div class="kpi-val" id="kpiCumCases">—</div>
      <div class="kpi-sub" id="kpiPeriodCases">Selected window: —</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Cumulative Deaths (to End Date)</div>
      <div class="kpi-val" id="kpiCumDeaths">—</div>
      <div class="kpi-sub" id="kpiPeriodDeaths">Selected window: —</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Peak 7-Day Moving Avg (Cases/day)</div>
      <div class="kpi-val" id="kpiPeakMa7">—</div>
      <div class="kpi-sub">Smoothed SQL window average</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Case Fatality Rate (CFR)</div>
      <div class="kpi-val" id="kpiCfr">—</div>
      <div class="kpi-sub" id="kpiVax">Avg peak full-vax: —</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Active ISO-3 Countries in Scope</div>
      <div class="kpi-val" id="kpiCountries">—</div>
      <div class="kpi-sub">Click map or continent bars to drill down</div>
    </div>
  </div>

  <!-- Tabs -->
  <div class="tabs">
    <button class="tab-btn active" data-tab="overview">1. Overview &amp; World Map</button>
    <button class="tab-btn" data-tab="trends">2. Daily / Weekly &amp; Cumulative SQL Trends</button>
    <button class="tab-btn" data-tab="compare">3. Country Comparison &amp; Milestones</button>
    <button class="tab-btn" data-tab="dq">4. Data Quality &amp; Source Cross-Check</button>
  </div>

  <!-- TAB 1: Overview & Map -->
  <div class="tab-panel active" id="tab-overview">
    <div class="card">
      <div class="card-header">
        <span class="card-title">Global Choropleth Map (Click any country to focus)</span>
        <span class="card-hint">ISO-3 geographic drill-down • Hover for full KPIs</span>
      </div>
      <div id="mapPlot" class="plot-tall"></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <span class="card-title">Continent Drill-Down (Click bar to filter)</span>
          <span class="card-hint">Cases &amp; CFR % in selected date range</span>
        </div>
        <div id="continentPlot" class="plot"></div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Top 10 Countries in Current Scope</span>
          <span class="card-hint">Ranked via SQL RANK() OVER (...)</span>
        </div>
        <div id="top10Plot" class="plot"></div>
      </div>
    </div>
  </div>

  <!-- TAB 2: Trends -->
  <div class="tab-panel" id="tab-trends">
    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <span class="card-title">Cases Trend: Raw Counts vs 7-Day &amp; 14-Day Moving Average</span>
          <span class="card-hint">Eliminates weekend &amp; Sunday reporting-delay spikes</span>
        </div>
        <div id="casesTrendPlot" class="plot"></div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Deaths Trend: Raw Counts vs 7-Day Moving Average</span>
          <span class="card-hint">SQL AVG() OVER (ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)</span>
        </div>
        <div id="deathsTrendPlot" class="plot"></div>
      </div>
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <span class="card-title">Cumulative Running Totals (SQL Window Function)</span>
          <span class="card-hint">SUM() OVER (ORDER BY date ROWS UNBOUNDED PRECEDING)</span>
        </div>
        <div id="cumPlot" class="plot"></div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Live SQL Window Query Executed</span>
          <span class="card-hint">Executed directly against SQLite star schema</span>
        </div>
        <pre class="sql-box" id="sqlPreview"></pre>
      </div>
    </div>
  </div>

  <!-- TAB 3: Country Comparison -->
  <div class="tab-panel" id="tab-compare">
    <div class="card">
      <div class="card-header">
        <span class="card-title">Multi-Country 7-Day Moving Average Comparison (per 100,000 Population)</span>
        <span class="card-hint">Toggle countries below to compare trajectories</span>
      </div>
      <div class="chips" id="compChips"></div>
      <div id="comparePlot" class="plot-tall"></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <span class="card-title">Speed of Spread: Days from 1,000 to 100,000 Cases</span>
          <span class="card-hint">Computed via SQL cumulative window milestones</span>
        </div>
        <div class="table-wrap">
          <table id="milestonesTable">
            <thead><tr><th>Country</th><th>Continent</th><th>1k Date</th><th>100k Date</th><th class="num">Days (1k → 100k)</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Country League Table (Current Scope)</span>
          <span class="card-hint">Click any row to focus that country</span>
        </div>
        <div class="table-wrap">
          <table id="countriesTable">
            <thead><tr><th>Country</th><th>Continent</th><th class="num">Cum Cases</th><th class="num">Cum Deaths</th><th class="num">CFR %</th><th class="num">Peak Vax %</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 4: Data Quality & Cross-Check -->
  <div class="tab-panel" id="tab-dq">
    <div class="grid-2">
      <div class="card">
        <div class="card-header">
          <span class="card-title">Automated Data Quality Audit (reports/data_quality_report.csv)</span>
          <span class="card-hint">AGG-01, DQ-01..DQ-04B checks</span>
        </div>
        <div class="table-wrap">
          <table id="dqTable">
            <thead><tr><th>Rule</th><th>Severity</th><th>Description</th><th class="num">Rows Affected</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Source Cross-Validation vs OWID Published Totals</span>
          <span class="card-hint">reports/cross_validation_report.csv</span>
        </div>
        <div class="table-wrap">
          <table id="cvTable">
            <thead><tr><th>Scope</th><th class="num">OWID Cases</th><th class="num">Pipeline Cases</th><th class="num">Var %</th><th class="num">OWID Deaths</th><th class="num">Pipeline Deaths</th><th class="num">Var %</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
const DEFAULT_COMP = ["USA", "IND", "BRA", "GBR", "DEU", "FRA", "ITA", "JPN"];
let selectedComp = new Set(DEFAULT_COMP);
let metaCache = null;
let latestData = null;

const fmtInt = (v) => v == null ? "—" : Math.round(v).toLocaleString("en-US");
const fmtDec = (v, d=2) => v == null ? "—" : Number(v).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d});

const darkLayout = (extra={}) => Object.assign({
  paper_bgcolor: "rgba(0,0,0,0)",
  plot_bgcolor: "rgba(15,23,42,0.55)",
  font: { color: "#e2e8f0", size: 12 },
  margin: { t: 24, r: 20, b: 42, l: 58 },
  xaxis: { gridcolor: "#334155" },
  yaxis: { gridcolor: "#334155" },
  legend: { orientation: "h", y: 1.12, x: 0 }
}, extra);

// Tab switching
document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("tab-" + btn.dataset.tab).classList.add("active");
    // Resize visible Plotly charts cleanly
    setTimeout(() => {
      document.querySelectorAll("#tab-" + btn.dataset.tab + " .plot, #tab-" + btn.dataset.tab + " .plot-tall")
        .forEach(el => { if (el.data) Plotly.Plots.resize(el); });
    }, 30);
  });
});

function populateCountryDropdown(continent) {
  const sel = document.getElementById("countrySelect");
  const prev = sel.value;
  sel.innerHTML = '<option value="GLOBAL">All / Scope Total</option>';
  const locs = metaCache.locations.filter(l => continent === "ALL" || l.continent === continent);
  locs.forEach(l => {
    const opt = document.createElement("option");
    opt.value = l.iso_code;
    opt.textContent = `${l.location} (${l.iso_code})`;
    sel.appendChild(opt);
  });
  if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
  else sel.value = "GLOBAL";
}

function buildComparisonChips() {
  const wrap = document.getElementById("compChips");
  wrap.innerHTML = "";
  const featured = ["USA","IND","BRA","GBR","DEU","FRA","ITA","JPN","CHN","RUS","ZAF","CAN","AUS","KOR"];
  featured.forEach(iso => {
    const loc = metaCache.locations.find(l => l.iso_code === iso);
    if (!loc) return;
    const chip = document.createElement("span");
    chip.className = "chip" + (selectedComp.has(iso) ? " selected" : "");
    chip.textContent = `${loc.location} (${iso})`;
    chip.onclick = () => {
      if (selectedComp.has(iso) && selectedComp.size > 1) selectedComp.delete(iso);
      else selectedComp.add(iso);
      chip.classList.toggle("selected", selectedComp.has(iso));
      refreshDashboard();
    };
    wrap.appendChild(chip);
  });
}

function renderStaticTables(meta) {
  const dqBody = document.querySelector("#dqTable tbody");
  dqBody.innerHTML = meta.dq_report.map(r => `
    <tr>
      <td><strong>${r.rule_id}</strong></td>
      <td>${r.severity}</td>
      <td>${r.description}</td>
      <td class="num">${fmtInt(r.count)}</td>
    </tr>
  `).join("");

  const cvBody = document.querySelector("#cvTable tbody");
  cvBody.innerHTML = meta.cross_validation.map(r => `
    <tr>
      <td><strong>${r.scope}</strong></td>
      <td class="num">${fmtInt(r.source_total_cases)}</td>
      <td class="num">${fmtInt(r.pipeline_total_cases)}</td>
      <td class="num">${fmtDec(r.case_variance_pct, 4)}%</td>
      <td class="num">${fmtInt(r.source_total_deaths)}</td>
      <td class="num">${fmtInt(r.pipeline_total_deaths)}</td>
      <td class="num">${fmtDec(r.death_variance_pct, 4)}%</td>
    </tr>
  `).join("");
}

function renderMap() {
  if (!latestData) return;
  const metric = document.getElementById("mapMetricSelect").value;
  const labels = {
    cum_cases_per_100k: "Cumulative Cases / 100k",
    cum_cases: "Cumulative Confirmed Cases",
    cum_deaths: "Cumulative Deaths",
    cfr_pct: "Case Fatality Rate (%)",
    vax_coverage_pct: "Peak Full Vaccination (%)",
    peak_ma7_per_100k: "Peak 7-Day MA Cases / 100k"
  };
  const rows = latestData.countries;
  const hover = rows.map(r =>
    `<b>${r.location}</b> (${r.continent})<br>` +
    `${labels[metric]}: ${r[metric] != null ? Number(r[metric]).toLocaleString() : "N/A"}<br>` +
    `Cum Cases: ${fmtInt(r.cum_cases)} | Deaths: ${fmtInt(r.cum_deaths)}<br>` +
    `CFR: ${fmtDec(r.cfr_pct)}% | Peak Vax: ${r.vax_coverage_pct != null ? fmtDec(r.vax_coverage_pct) + "%" : "N/A"}`
  );
  const trace = [{
    type: "choropleth",
    locationmode: "ISO-3",
    locations: rows.map(r => r.iso_code),
    z: rows.map(r => r[metric]),
    text: hover,
    hoverinfo: "text",
    colorscale: "YlOrRd",
    colorbar: { title: { text: labels[metric], font: { color: "#e2e8f0" } }, tickfont: { color: "#e2e8f0" } },
    marker: { line: { color: "#1e293b", width: 0.6 } }
  }];
  const layout = {
    paper_bgcolor: "rgba(0,0,0,0)",
    geo: {
      bgcolor: "rgba(15,23,42,0.55)",
      showframe: false,
      showcoastlines: true,
      coastlinecolor: "#475569",
      projection: { type: "natural earth" },
      landcolor: "#1e293b",
      showocean: true,
      oceancolor: "#0f172a"
    },
    margin: { t: 10, r: 10, b: 10, l: 10 },
    font: { color: "#e2e8f0" }
  };
  Plotly.react("mapPlot", trace, layout, { responsive: true });
  const mapEl = document.getElementById("mapPlot");
  mapEl.removeAllListeners && mapEl.removeAllListeners("plotly_click");
  mapEl.on("plotly_click", (ev) => {
    if (ev.points && ev.points[0]) {
      const iso = ev.points[0].location;
      document.getElementById("countrySelect").value = iso;
      refreshDashboard();
    }
  });
}

function renderDashboard(data) {
  latestData = data;
  const kpi = data.kpi;
  document.getElementById("scopeBadge").textContent = kpi.scope_label;
  document.getElementById("kpiCumCases").textContent = fmtInt(kpi.cum_cases);
  document.getElementById("kpiPeriodCases").textContent = `Window total: ${fmtInt(kpi.period_cases)}`;
  document.getElementById("kpiCumDeaths").textContent = fmtInt(kpi.cum_deaths);
  document.getElementById("kpiPeriodDeaths").textContent = `Window total: ${fmtInt(kpi.period_deaths)}`;
  document.getElementById("kpiPeakMa7").textContent = fmtInt(kpi.peak_ma7_cases);
  document.getElementById("kpiCfr").textContent = `${fmtDec(kpi.cfr_pct)}%`;
  document.getElementById("kpiVax").textContent = `Peak full-vax: ${kpi.vax_coverage_pct != null ? fmtDec(kpi.vax_coverage_pct, 1) + "%" : "N/A"}`;
  document.getElementById("kpiCountries").textContent = fmtInt(kpi.countries_count);

  renderMap();

  // Continent drill-down chart
  const conts = data.continents;
  Plotly.react("continentPlot", [{
    type: "bar",
    x: conts.map(c => c.continent),
    y: conts.map(c => c.period_cases),
    text: conts.map(c => `CFR ${fmtDec(c.period_cfr_pct)}%`),
    marker: { color: "#38bdf8" }
  }], darkLayout({ yaxis: { title: "Period Cases", gridcolor: "#334155" } }), { responsive: true });
  const contEl = document.getElementById("continentPlot");
  contEl.removeAllListeners && contEl.removeAllListeners("plotly_click");
  contEl.on("plotly_click", (ev) => {
    if (ev.points && ev.points[0]) {
      const cont = ev.points[0].x;
      document.getElementById("continentSelect").value = cont;
      populateCountryDropdown(cont);
      refreshDashboard();
    }
  });

  // Top 10 bar chart
  const top10 = [...data.countries].sort((a, b) => (b.period_cases || 0) - (a.period_cases || 0)).slice(0, 10).reverse();
  Plotly.react("top10Plot", [{
    type: "bar",
    orientation: "h",
    y: top10.map(r => r.location),
    x: top10.map(r => r.period_cases),
    marker: { color: "#818cf8" }
  }], darkLayout({ margin: { t: 20, r: 20, b: 40, l: 130 }, xaxis: { title: "Cases in Date Window", gridcolor: "#334155" } }), { responsive: true });

  // Trend charts
  const dates = data.trend.map(r => r.date);
  Plotly.react("casesTrendPlot", [
    { type: "bar", x: dates, y: data.trend.map(r => r.raw_cases), name: "Raw Cases", marker: { color: "rgba(56,189,248,0.32)" } },
    { type: "scatter", mode: "lines", x: dates, y: data.trend.map(r => r.ma7_cases), name: "7-Day MA", line: { color: "#38bdf8", width: 2.3 } },
    { type: "scatter", mode: "lines", x: dates, y: data.trend.map(r => r.ma14_cases), name: "14-Day MA", line: { color: "#fbbf24", width: 1.6, dash: "dot" } }
  ], darkLayout({ yaxis: { title: "Cases", gridcolor: "#334155" } }), { responsive: true });

  Plotly.react("deathsTrendPlot", [
    { type: "bar", x: dates, y: data.trend.map(r => r.raw_deaths), name: "Raw Deaths", marker: { color: "rgba(248,113,113,0.32)" } },
    { type: "scatter", mode: "lines", x: dates, y: data.trend.map(r => r.ma7_deaths), name: "7-Day MA Deaths", line: { color: "#f87171", width: 2.3 } }
  ], darkLayout({ yaxis: { title: "Deaths", gridcolor: "#334155" } }), { responsive: true });

  Plotly.react("cumPlot", [
    { type: "scatter", mode: "lines", fill: "tozeroy", x: dates, y: data.trend.map(r => r.cum_cases), name: "Cumulative Cases", line: { color: "#34d399", width: 2 } },
    { type: "scatter", mode: "lines", x: dates, y: data.trend.map(r => r.cum_deaths), name: "Cumulative Deaths (R)", yaxis: "y2", line: { color: "#f87171", width: 2 } }
  ], darkLayout({
    yaxis: { title: "Cumulative Cases", gridcolor: "#334155" },
    yaxis2: { title: "Cumulative Deaths", overlaying: "y", side: "right", showgrid: false }
  }), { responsive: true });

  document.getElementById("sqlPreview").textContent = data.executed_sql;

  // Comparison chart
  Plotly.react("comparePlot", data.comparison.map(s => ({
    type: "scatter",
    mode: "lines",
    x: s.dates,
    y: s.ma7_per_100k,
    name: s.location,
    line: { width: 2 }
  })), darkLayout({ yaxis: { title: "7-Day MA Cases per 100k", gridcolor: "#334155" } }), { responsive: true });

  // Milestones table
  document.querySelector("#milestonesTable tbody").innerHTML = data.milestones.map(m => `
    <tr>
      <td><strong>${m.location}</strong></td>
      <td>${m.continent}</td>
      <td>${m.date_1k}</td>
      <td>${m.date_100k}</td>
      <td class="num"><strong>${fmtInt(m.days_1k_to_100k)}</strong></td>
    </tr>
  `).join("");

  // Countries league table
  const cBody = document.querySelector("#countriesTable tbody");
  cBody.innerHTML = data.countries.slice(0, 60).map(r => `
    <tr style="cursor:pointer" data-iso="${r.iso_code}">
      <td><strong>${r.location}</strong></td>
      <td>${r.continent}</td>
      <td class="num">${fmtInt(r.cum_cases)}</td>
      <td class="num">${fmtInt(r.cum_deaths)}</td>
      <td class="num">${fmtDec(r.cfr_pct)}%</td>
      <td class="num">${r.vax_coverage_pct != null ? fmtDec(r.vax_coverage_pct) + "%" : "—"}</td>
    </tr>
  `).join("");
  cBody.querySelectorAll("tr").forEach(tr => {
    tr.onclick = () => {
      document.getElementById("countrySelect").value = tr.dataset.iso;
      refreshDashboard();
    };
  });
}

async function refreshDashboard() {
  const status = document.getElementById("statusText");
  status.textContent = "Running SQL window queries...";
  const qs = new URLSearchParams({
    continent: document.getElementById("continentSelect").value,
    focus_country: document.getElementById("countrySelect").value,
    start_date: document.getElementById("startDate").value,
    end_date: document.getElementById("endDate").value,
    granularity: document.getElementById("granularitySelect").value,
    countries: [...selectedComp].join(",")
  });
  const resp = await fetch("/api/dashboard?" + qs.toString());
  const data = await resp.json();
  renderDashboard(data);
  status.textContent = "SQLite Warehouse Ready";
}

async function init() {
  const resp = await fetch("/api/meta");
  metaCache = await resp.json();
  const contSel = document.getElementById("continentSelect");
  metaCache.continents.forEach(c => {
    const opt = document.createElement("option");
    opt.value = c;
    opt.textContent = c;
    contSel.appendChild(opt);
  });
  document.getElementById("startDate").value = metaCache.min_date;
  document.getElementById("endDate").value = metaCache.max_date;
  populateCountryDropdown("ALL");
  buildComparisonChips();
  renderStaticTables(metaCache);

  // Support optional URL parameters (?tab=overview|trends|compare|dq&country=USA&continent=...&granularity=weekly)
  const urlParams = new URLSearchParams(window.location.search);
  const qCont = urlParams.get("continent");
  if (qCont && [...contSel.options].some(o => o.value === qCont)) {
    contSel.value = qCont;
    populateCountryDropdown(qCont);
  }
  const qCountry = urlParams.get("country");
  if (qCountry && [...document.getElementById("countrySelect").options].some(o => o.value === qCountry)) {
    document.getElementById("countrySelect").value = qCountry;
  }
  const qGran = urlParams.get("granularity");
  if (qGran === "daily" || qGran === "weekly") {
    document.getElementById("granularitySelect").value = qGran;
  }
  const qTab = urlParams.get("tab");
  if (qTab) {
    const targetBtn = document.querySelector(`.tab-btn[data-tab="${qTab}"]`);
    if (targetBtn) {
      document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
      targetBtn.classList.add("active");
      document.getElementById("tab-" + qTab).classList.add("active");
    }
  }

  contSel.onchange = () => {
    populateCountryDropdown(contSel.value);
    refreshDashboard();
  };
  document.getElementById("countrySelect").onchange = refreshDashboard;
  document.getElementById("granularitySelect").onchange = refreshDashboard;
  document.getElementById("mapMetricSelect").onchange = renderMap;
  document.getElementById("applyBtn").onclick = refreshDashboard;
  document.getElementById("resetBtn").onclick = () => {
    contSel.value = "ALL";
    populateCountryDropdown("ALL");
    document.getElementById("countrySelect").value = "GLOBAL";
    document.getElementById("startDate").value = metaCache.min_date;
    document.getElementById("endDate").value = metaCache.max_date;
    document.getElementById("granularitySelect").value = "daily";
    selectedComp = new Set(DEFAULT_COMP);
    buildComparisonChips();
    refreshDashboard();
  };
  await refreshDashboard();
}
init();
</script>
</body>
</html>
"""


def _clean_for_json(obj):
    """Recursively replace float NaN/Inf with None so JSON serialization is strictly valid."""
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _clean_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_for_json(v) for v in obj]
    return obj


class DashboardHandler(BaseHTTPRequestHandler):
    """Serves the local HTML app, bundled Plotly.js, and SQLite JSON endpoints."""

    def log_message(self, format, *args):
        log.debug(format, *args)

    def _send_bytes(self, code: int, content_type: str, payload: bytes, cache: bool = False):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        if cache:
            self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/":
            self._send_bytes(200, "text/html; charset=utf-8", DASHBOARD_HTML.encode("utf-8"))
        elif path == "/plotly.min.js":
            self._send_bytes(200, "application/javascript; charset=utf-8", PLOTLY_JS_BYTES, cache=True)
        elif path == "/api/meta":
            payload = json.dumps(_clean_for_json(query_meta()), allow_nan=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", payload)
        elif path == "/api/dashboard":
            raw_qs = urllib.parse.parse_qs(parsed.query)
            params = {k: v[0] for k, v in raw_qs.items() if v}
            payload = json.dumps(_clean_for_json(query_dashboard(params)), allow_nan=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", payload)
        else:
            self._send_bytes(404, "text/plain; charset=utf-8", b"Not Found")


def main():
    parser = argparse.ArgumentParser(description="Run COVID-19 Interactive Dashboard")
    parser.add_argument("--port", type=int, default=8050, help="HTTP port (default: 8050)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open OS browser")
    args = parser.parse_args()

    ensure_sqlite_db()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler)
    url = f"http://127.0.0.1:{args.port}/"
    log.info("COVID-19 Interactive Dashboard running at %s", url)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down dashboard server...")
        server.server_close()


if __name__ == "__main__":
    main()
