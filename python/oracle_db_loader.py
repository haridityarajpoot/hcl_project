#!/usr/bin/env python3
"""
COVID-19 Trend Analysis — Oracle DB Loader
===========================================
File   : oracle_db_loader.py
Purpose: Load cleaned Pandas DataFrame → Oracle via cx_Oracle
Requires: cx_Oracle, pandas, python-dotenv
"""

import os
import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

try:
    import cx_Oracle
    ORACLE_AVAILABLE = True
except ImportError:
    ORACLE_AVAILABLE = False
    log.warning("cx_Oracle not installed — Oracle loading disabled.")

# ─── Config from env ───────────────────────────────────────────────────────────
DB_USER     = os.getenv("COVID_DB_USER",     "covid_dw")
DB_PASSWORD = os.getenv("COVID_DB_PASSWORD", "")
DB_DSN      = os.getenv("COVID_DB_DSN",      "localhost:1521/ORCLPDB1")
# Example: export COVID_DB_DSN="myhost:1521/ORCLPDB1"
# ──────────────────────────────────────────────────────────────────────────────


def get_connection():
    """Return an Oracle connection. Raises if not available."""
    if not ORACLE_AVAILABLE:
        raise RuntimeError("cx_Oracle is not installed.")
    return cx_Oracle.connect(user=DB_USER, password=DB_PASSWORD, dsn=DB_DSN)


def bulk_insert_staging(df: pd.DataFrame, batch_size: int = 1000):
    """
    Insert cleaned DataFrame rows into STG_COVID_RAW using executemany.
    Maps DataFrame columns to staging table columns.
    """
    col_map = {
        "iso_code":               "raw_iso_code",
        "location":               "raw_location",
        "date":                   "report_date",
        "total_cases":            "total_cases",
        "total_deaths":           "total_deaths",
        "total_tests":            "total_tests",
        "total_vaccinations":     "total_vaccinations",
        "people_fully_vaccinated":"people_fully_vax",
        "new_cases":              "new_cases_raw",
        "new_deaths":             "new_deaths_raw",
        "new_tests":              "new_tests_raw",
        "new_vaccinations":       "new_vaccinations_raw",
        "population":             "population_raw",
    }

    df_stage = df[[c for c in col_map if c in df.columns]].rename(columns=col_map)
    df_stage["source_code"] = "OWID"

    # Convert date to Python date object
    if "report_date" in df_stage.columns:
        df_stage["report_date"] = pd.to_datetime(df_stage["report_date"]).dt.date

    sql = """
        INSERT INTO stg_covid_raw (
            source_code, raw_iso_code, raw_location, report_date,
            total_cases, total_deaths, total_tests, total_vaccinations,
            people_fully_vax,
            new_cases_raw, new_deaths_raw, new_tests_raw, new_vaccinations_raw,
            population_raw
        ) VALUES (
            :source_code, :raw_iso_code, :raw_location, :report_date,
            :total_cases, :total_deaths, :total_tests, :total_vaccinations,
            :people_fully_vax,
            :new_cases_raw, :new_deaths_raw, :new_tests_raw, :new_vaccinations_raw,
            :population_raw
        )
    """

    rows = df_stage.where(pd.notna(df_stage), None).to_dict("records")

    with get_connection() as conn:
        cursor = conn.cursor()
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            cursor.executemany(sql, batch)
            conn.commit()
            log.info("Inserted batch %d/%d (%d rows)",
                     i // batch_size + 1,
                     (len(rows) + batch_size - 1) // batch_size,
                     len(batch))
        log.info("Total inserted: %d rows into STG_COVID_RAW", len(rows))


def run_etl_procedure(source_code: str = "OWID"):
    """Call PKG_COVID_ETL.RUN_FULL_ETL stored procedure."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.callproc("pkg_covid_etl.run_full_etl", [source_code])
        log.info("ETL procedure completed for source: %s", source_code)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    # Example standalone run:
    # 1. Load cleaned CSV
    proc_csv = Path(__file__).parent.parent / "data" / "processed" / "covid19_cleaned_enriched.csv"
    df = pd.read_csv(proc_csv, low_memory=False)
    # 2. Push to staging
    bulk_insert_staging(df)
    # 3. Run ETL stored proc
    run_etl_procedure("OWID")
