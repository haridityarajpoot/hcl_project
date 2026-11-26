#!/usr/bin/env python3
"""
COVID-19 Trend Analysis — Data Cleaning & Moving Average Pipeline
=================================================================
File     : covid19_cleaning_pipeline.py
Purpose  : Ingest raw OWID CSV -> clean DQ issues -> compute moving averages,
           weekly rollups, and rate KPIs -> cross-validate vs source totals ->
           export CSV/Excel summaries + PNG trend/comparison charts.
Requires : pandas, numpy, requests, matplotlib, seaborn, openpyxl
"""

import io
import logging
import warnings
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # Headless rendering for batch execution
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

warnings.filterwarnings("ignore")

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_RAW = BASE_DIR / "data" / "raw"
DATA_PROC = BASE_DIR / "data" / "processed"
REPORTS_DIR = BASE_DIR / "reports"
CHARTS_DIR = REPORTS_DIR / "charts"

for d in [DATA_RAW, DATA_PROC, DATA_PROC / "by_continent", REPORTS_DIR, CHARTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)

OWID_URL = (
    "https://raw.githubusercontent.com/owid/covid-19-data/"
    "master/public/data/owid-covid-data.csv"
)

OWID_COLS = [
    "iso_code", "continent", "location", "date",
    "total_cases", "new_cases", "total_deaths", "new_deaths",
    "total_tests", "new_tests", "total_vaccinations",
    "people_vaccinated", "people_fully_vaccinated",
    "new_vaccinations", "population", "population_density",
    "median_age", "gdp_per_capita", "hospital_beds_per_thousand",
]

COUNTRIES_OF_INTEREST = [
    "United States", "India", "Brazil", "United Kingdom",
    "Germany", "France", "Italy", "Russia", "South Africa",
    "Japan", "Canada", "Australia", "China",
]

COMPARISON_COUNTRIES = [
    "United States", "India", "Brazil", "United Kingdom",
    "Germany", "France", "Italy", "Japan",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 1. INGESTION
# ─────────────────────────────────────────────────────────────────────────────

def load_owid_data(use_local: bool = True) -> pd.DataFrame:
    """Load OWID COVID-19 dataset from local cache or GitHub, with synthetic fallback."""
    local_path = DATA_RAW / "owid-covid-data.csv"

    if use_local and local_path.exists():
        log.info("Loading OWID data from local cache: %s", local_path)
        return pd.read_csv(local_path, low_memory=False)

    log.info("Downloading OWID data from %s", OWID_URL)
    try:
        import requests
        resp = requests.get(OWID_URL, timeout=60)
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text), low_memory=False)
        df.to_csv(local_path, index=False)
        log.info("Saved raw data to %s", local_path)
        return df
    except Exception as exc:
        log.error("Download failed (%s). Generating synthetic demo data.", exc)
        return generate_synthetic_data()


def generate_synthetic_data() -> pd.DataFrame:
    """Generate synthetic wave data with negative corrections and missing days for offline mode."""
    log.info("Generating synthetic demo data...")
    rng = np.random.default_rng(42)
    dates = pd.date_range("2020-01-22", "2023-05-11", freq="D")
    n_dates = len(dates)

    countries = {
        "USA": ("United States", "North America", 331_000_000),
        "IND": ("India", "Asia", 1_380_000_000),
        "BRA": ("Brazil", "South America", 215_000_000),
        "GBR": ("United Kingdom", "Europe", 67_000_000),
        "DEU": ("Germany", "Europe", 83_000_000),
        "FRA": ("France", "Europe", 67_000_000),
        "ITA": ("Italy", "Europe", 60_000_000),
        "ZAF": ("South Africa", "Africa", 59_000_000),
        "JPN": ("Japan", "Asia", 125_000_000),
        "CAN": ("Canada", "North America", 38_000_000),
    }

    rows = []
    for iso, (country, continent, pop) in countries.items():
        t = np.linspace(0, 10 * np.pi, n_dates)
        wave = np.maximum((np.sin(t) + 1.5) * pop * 0.00005 + rng.exponential(pop * 0.000015, n_dates), 0)

        neg_idx = rng.choice(n_dates, size=int(n_dates * 0.01), replace=False)
        wave[neg_idx] *= -0.5

        miss_idx = rng.choice(n_dates, size=int(n_dates * 0.02), replace=False)
        wave[miss_idx] = np.nan

        cum_cases = np.nancumsum(np.maximum(wave, 0))
        cum_deaths = np.round(cum_cases * rng.uniform(0.005, 0.03, n_dates), 0)

        for i, dt in enumerate(dates):
            daily = wave[i]
            rows.append({
                "iso_code": iso,
                "continent": continent,
                "location": country,
                "date": dt.strftime("%Y-%m-%d"),
                "new_cases": daily if not np.isnan(daily) else np.nan,
                "total_cases": cum_cases[i],
                "new_deaths": max(rng.poisson(max(daily, 0) * 0.015) if not np.isnan(daily) else 0, 0),
                "total_deaths": cum_deaths[i],
                "new_tests": rng.poisson(max(daily * 10 if not np.isnan(daily) else 0, 0)),
                "new_vaccinations": rng.poisson(max(pop * 0.001 * max(np.sin(t[i] * 0.5), 0), 0)),
                "people_fully_vaccinated": np.nan,
                "population": pop,
                "population_density": rng.uniform(10, 300),
                "median_age": rng.uniform(28, 46),
                "gdp_per_capita": rng.uniform(2000, 65000),
                "hospital_beds_per_thousand": rng.uniform(0.5, 8.0),
            })

    return pd.DataFrame(rows)


# ─────────────────────────────────────────────────────────────────────────────
# 2. DATA QUALITY TRACKING & CLEANING
# ─────────────────────────────────────────────────────────────────────────────

class DataQualityReport:
    """Accumulates DQ findings across all cleaning steps."""

    def __init__(self):
        self.issues: list[dict] = []

    def log(self, rule_id: str, severity: str, description: str, count: int = 0):
        self.issues.append({
            "rule_id": rule_id,
            "severity": severity,
            "description": description,
            "count": int(count),
            "timestamp": datetime.now().isoformat(),
        })
        log.warning("[%s] %s — %d rows affected", rule_id, description, int(count))

    def to_dataframe(self) -> pd.DataFrame:
        return pd.DataFrame(self.issues)


def clean_covid_data(df: pd.DataFrame, dq: DataQualityReport) -> pd.DataFrame:
    """
    Clean raw OWID dataset:
      1. Select relevant columns and parse dates
      2. Remove OWID_* aggregate/subnational pseudo-locations (keep ISO-3 countries)
      3. Coalesce duplicate (iso_code, date) rows keeping non-null values
      4. Clip negative daily counts to 0 and flag cumulative downward revisions
      5. Fill calendar date gaps and null daily counts (forward-fill metadata)
      6. Recompute monotonic cumulative totals from cleaned daily counts
    """
    log.info("Starting data cleaning pipeline...")

    keep = [c for c in OWID_COLS if c in df.columns]
    df = df[keep].copy()

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df.dropna(subset=["date", "iso_code"], inplace=True)
    df.sort_values(["iso_code", "date"], inplace=True)
    df.reset_index(drop=True, inplace=True)

    # Remove OWID aggregate / non-ISO-3 pseudo-locations
    agg_mask = df["iso_code"].str.startswith("OWID_", na=False)
    n_agg = int(agg_mask.sum())
    if n_agg:
        dq.log("AGG-01", "INFO", "OWID_* aggregate/subnational rows excluded", n_agg)
    df = df[~agg_mask].copy()

    # Coalesce duplicate (iso_code, date) rows without discarding non-null fields
    dup_count = int(df.duplicated(subset=["iso_code", "date"]).sum())
    if dup_count:
        dq.log("DQ-01", "CRITICAL", "Duplicate (iso_code, date) rows coalesced", dup_count)
        df = df.groupby(["iso_code", "date"], as_index=False).first()

    # Clip negative daily counts
    for col in ["new_cases", "new_deaths", "new_tests", "new_vaccinations"]:
        if col not in df.columns:
            continue
        neg_mask = df[col].fillna(0) < 0
        n_neg = int(neg_mask.sum())
        df[f"{col}_neg_flag"] = neg_mask.astype(int)
        if n_neg:
            dq.log("DQ-02", "CRITICAL", f"Negative values in '{col}' clipped to 0", n_neg)
            df.loc[neg_mask, col] = 0

    # Detect cumulative downward revisions before reindexing
    df["total_cases_diff"] = df.groupby("iso_code")["total_cases"].diff().fillna(0)
    df["total_deaths_diff"] = df.groupby("iso_code")["total_deaths"].diff().fillna(0)
    df["cum_neg_revision_flag"] = (
        (df["total_cases_diff"] < 0) | (df["total_deaths_diff"] < 0)
    ).astype(int)

    n_rev_cases = int((df["total_cases_diff"] < 0).sum())
    n_rev_major = int((df["total_cases_diff"] < -1000).sum())
    n_rev_deaths = int((df["total_deaths_diff"] < 0).sum())
    if n_rev_cases:
        dq.log("DQ-03", "HIGH", "Cumulative total_cases downward revisions (all)", n_rev_cases)
    if n_rev_major:
        dq.log("DQ-03M", "HIGH", "Cumulative total_cases downward revisions (> 1,000)", n_rev_major)
    if n_rev_deaths:
        dq.log("DQ-03D", "HIGH", "Cumulative total_deaths downward revisions (all)", n_rev_deaths)

    # Fill missing calendar days and null daily counts per country
    meta_cols = [
        "location", "continent", "population",
        "population_density", "median_age",
        "gdp_per_capita", "hospital_beds_per_thousand",
    ]
    daily_cols = ["new_cases", "new_deaths", "new_tests", "new_vaccinations"]

    filled_rows = []
    total_cal_gaps = 0
    total_null_cases = 0

    for iso, grp in df.groupby("iso_code", sort=False):
        orig_dates = set(grp["date"])
        full_range = pd.date_range(grp["date"].min(), grp["date"].max(), freq="D")
        grp = grp.set_index("date").reindex(full_range)
        grp.index.name = "date"
        grp["iso_code"] = iso

        cal_gap = ~grp.index.isin(orig_dates)
        null_daily = grp["new_cases"].isna() if "new_cases" in grp.columns else pd.Series(False, index=grp.index)

        total_cal_gaps += int(cal_gap.sum())
        total_null_cases += int((null_daily & ~cal_gap).sum())

        grp["calendar_gap_flag"] = cal_gap.astype(int)
        grp["day_filled_flag"] = (cal_gap | null_daily).astype(int)

        for mc in meta_cols:
            if mc in grp.columns:
                grp[mc] = grp[mc].ffill().bfill()

        for col in daily_cols:
            if col in grp.columns:
                grp[col] = grp[col].fillna(0)

        for fc in ["new_cases_neg_flag", "new_deaths_neg_flag",
                   "new_tests_neg_flag", "new_vaccinations_neg_flag",
                   "cum_neg_revision_flag"]:
            if fc in grp.columns:
                grp[fc] = grp[fc].fillna(0).astype(int)

        filled_rows.append(grp.reset_index())

    df = pd.concat(filled_rows, ignore_index=True)

    if total_cal_gaps:
        dq.log("DQ-04A", "HIGH", "Missing calendar dates inserted and zero-filled", total_cal_gaps)
    if total_null_cases:
        dq.log("DQ-04B", "MEDIUM", "Null daily new_cases on existing rows zero-filled", total_null_cases)

    # Recompute monotonic cumulative totals from cleaned daily counts
    for daily, cumulative in [
        ("new_cases", "total_cases_clean"),
        ("new_deaths", "total_deaths_clean"),
        ("new_tests", "total_tests_clean"),
        ("new_vaccinations", "total_vax_clean"),
    ]:
        if daily in df.columns:
            df[cumulative] = df.groupby("iso_code")[daily].cumsum()

    # Check ISO-3 code validity & population > 0
    invalid_iso = int((df["iso_code"].str.len() != 3).sum())
    if invalid_iso:
        dq.log("DQ-05", "HIGH", "Non-ISO-3 country codes remaining", invalid_iso)

    bad_pop = int((df["population"].fillna(0) <= 0).sum()) if "population" in df.columns else len(df)
    if bad_pop:
        dq.log("DQ-06", "MEDIUM", "Rows missing valid population > 0", bad_pop)

    log.info("Cleaning complete. Shape: %s", df.shape)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# 3. MOVING AVERAGES, WEEKLY AGGREGATION & RATE KPIS
# ─────────────────────────────────────────────────────────────────────────────

def compute_moving_averages(df: pd.DataFrame) -> pd.DataFrame:
    """Compute 7-day/14-day rolling averages, WoW growth, and epidemiological rate KPIs."""
    log.info("Computing moving averages and rate KPIs...")

    df = df.sort_values(["iso_code", "date"]).reset_index(drop=True)
    grouped = df.groupby("iso_code", sort=False)

    for col in ["new_cases", "new_deaths", "new_tests"]:
        if col not in df.columns:
            continue
        df[f"ma7_{col}"] = grouped[col].transform(
            lambda s: s.rolling(7, min_periods=1).mean()
        ).round(2)
        df[f"ma14_{col}"] = grouped[col].transform(
            lambda s: s.rolling(14, min_periods=1).mean()
        ).round(2)

    if "new_cases" in df.columns:
        week_avg = grouped["new_cases"].transform(lambda s: s.rolling(7, min_periods=7).mean())
        prev_week_avg = week_avg.groupby(df["iso_code"]).shift(7)
        df["wow_growth_pct"] = (
            (week_avg / prev_week_avg.replace(0, np.nan) - 1) * 100
        ).round(2)

    if "population" in df.columns:
        pop = df["population"].replace(0, np.nan)
        if "new_cases" in df.columns:
            df["cases_per_100k"] = (df["new_cases"] / pop * 100_000).round(4)
        if "new_deaths" in df.columns:
            df["deaths_per_100k"] = (df["new_deaths"] / pop * 100_000).round(4)
        if "people_fully_vaccinated" in df.columns:
            df["vax_coverage_pct"] = (df["people_fully_vaccinated"] / pop * 100).round(2)

    if "total_cases_clean" in df.columns and "total_deaths_clean" in df.columns:
        df["cfr_pct"] = np.where(
            df["total_cases_clean"] > 0,
            (df["total_deaths_clean"] / df["total_cases_clean"] * 100).round(4),
            np.nan,
        )

    if "new_tests" in df.columns and "new_cases" in df.columns:
        df["positivity_rate_pct"] = np.where(
            df["new_tests"] > 0,
            (df["new_cases"] / df["new_tests"] * 100).round(4),
            np.nan,
        )

    log.info("Moving averages computed. Shape: %s", df.shape)
    return df


def compute_weekly_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate daily data to ISO week (Monday-start) per country."""
    log.info("Computing weekly aggregates...")
    tmp = df.copy()
    tmp["week_start"] = tmp["date"].dt.to_period("W-SUN").apply(lambda p: p.start_time)

    agg_dict = {
        "new_cases": "sum",
        "new_deaths": "sum",
        "new_tests": "sum",
        "ma7_new_cases": "mean",
        "total_cases_clean": "max",
        "total_deaths_clean": "max",
        "population": "max",
    }
    agg_dict = {k: v for k, v in agg_dict.items() if k in tmp.columns}

    weekly = (
        tmp.groupby(["iso_code", "location", "continent", "week_start"], as_index=False)
        .agg(agg_dict)
        .rename(columns={
            "new_cases": "weekly_cases",
            "new_deaths": "weekly_deaths",
            "new_tests": "weekly_tests",
            "ma7_new_cases": "avg_7d_ma_cases",
            "total_cases_clean": "cum_cases_eow",
            "total_deaths_clean": "cum_deaths_eow",
        })
    )
    if "avg_7d_ma_cases" in weekly.columns:
        weekly["avg_7d_ma_cases"] = weekly["avg_7d_ma_cases"].round(2)
    if "weekly_cases" in weekly.columns and "population" in weekly.columns:
        weekly["weekly_cases_per_100k"] = np.where(
            weekly["population"] > 0,
            (weekly["weekly_cases"] / weekly["population"] * 100_000).round(2),
            np.nan,
        )
    return weekly


# ─────────────────────────────────────────────────────────────────────────────
# 4. SOURCE CROSS-VALIDATION
# ─────────────────────────────────────────────────────────────────────────────

def cross_validate_against_source(df_raw: pd.DataFrame, df_clean: pd.DataFrame) -> pd.DataFrame:
    """Reconcile cleaned cumulative totals against OWID published World and top-country totals."""
    log.info("Cross-validating cleaned totals against raw OWID source...")
    records = []

    # 1. Global reconciliation (OWID_WRL vs sum of countries + Kosovo - downward revisions)
    wrl = df_raw[df_raw["iso_code"] == "OWID_WRL"]
    if not wrl.empty:
        wrl_cases = float(wrl["total_cases"].max())
        wrl_deaths = float(wrl["total_deaths"].max())

        kos = df_raw[df_raw["iso_code"] == "OWID_KOS"]
        kos_cases = float(kos["total_cases"].max()) if not kos.empty else 0.0
        kos_deaths = float(kos["total_deaths"].max()) if not kos.empty else 0.0

        clean_cases = float(df_clean["new_cases"].sum())
        clean_deaths = float(df_clean["new_deaths"].sum())

        neg_case_revs = float(df_clean.loc[df_clean["total_cases_diff"] < 0, "total_cases_diff"].sum())
        neg_death_revs = float(df_clean.loc[df_clean["total_deaths_diff"] < 0, "total_deaths_diff"].sum())

        reconciled_cases = clean_cases + kos_cases + neg_case_revs
        reconciled_deaths = clean_deaths + kos_deaths + neg_death_revs

        records.append({
            "scope": "Global (reconciled incl. Kosovo & neg revisions)",
            "source_total_cases": int(wrl_cases),
            "pipeline_total_cases": int(reconciled_cases),
            "case_variance_pct": round((reconciled_cases - wrl_cases) / wrl_cases * 100, 4),
            "source_total_deaths": int(wrl_deaths),
            "pipeline_total_deaths": int(reconciled_deaths),
            "death_variance_pct": round((reconciled_deaths - wrl_deaths) / wrl_deaths * 100, 4),
        })

    # 2. Country-level reconciliation for key countries
    raw_countries = df_raw[~df_raw["iso_code"].str.startswith("OWID_", na=False)]
    raw_max = raw_countries.groupby("location", as_index=False)[["total_cases", "total_deaths"]].max()
    clean_max = df_clean.groupby("location", as_index=False)[["total_cases_clean", "total_deaths_clean"]].max()

    merged = clean_max.merge(raw_max, on="location", how="inner")
    merged = merged[merged["location"].isin(COUNTRIES_OF_INTEREST)].sort_values(
        "total_cases", ascending=False
    )

    for _, row in merged.iterrows():
        sc = float(row["total_cases"]) if pd.notna(row["total_cases"]) else 0.0
        pc = float(row["total_cases_clean"])
        sd = float(row["total_deaths"]) if pd.notna(row["total_deaths"]) else 0.0
        pd_val = float(row["total_deaths_clean"])
        records.append({
            "scope": row["location"],
            "source_total_cases": int(sc),
            "pipeline_total_cases": int(pc),
            "case_variance_pct": round((pc - sc) / sc * 100, 4) if sc > 0 else 0.0,
            "source_total_deaths": int(sd),
            "pipeline_total_deaths": int(pd_val),
            "death_variance_pct": round((pd_val - sd) / sd * 100, 4) if sd > 0 else 0.0,
        })

    return pd.DataFrame(records)


# ─────────────────────────────────────────────────────────────────────────────
# 5. VISUALISATION
# ─────────────────────────────────────────────────────────────────────────────

def plot_country_trends(df: pd.DataFrame, countries: list[str], out_dir: Path):
    """Plot 3-panel daily + 7-day MA chart for each country."""
    sns.set_theme(style="darkgrid", palette="tab10")
    out_dir.mkdir(parents=True, exist_ok=True)

    for country in countries:
        sub = df[df["location"] == country].sort_values("date").copy()
        if sub.empty:
            continue

        fig, axes = plt.subplots(3, 1, figsize=(14, 10), sharex=True)
        fig.suptitle(f"COVID-19 Trend — {country}", fontsize=16, fontweight="bold")

        axes[0].bar(sub["date"], sub["new_cases"], color="steelblue", alpha=0.35, width=1, label="Daily New Cases")
        axes[0].plot(sub["date"], sub["ma7_new_cases"], color="navy", lw=2, label="7-Day MA")
        axes[0].set_ylabel("Cases")
        axes[0].legend(loc="upper left")
        axes[0].set_title("Daily New Cases & 7-Day Moving Average")

        axes[1].bar(sub["date"], sub["new_deaths"], color="crimson", alpha=0.35, width=1, label="Daily New Deaths")
        axes[1].plot(sub["date"], sub["ma7_new_deaths"], color="darkred", lw=2, label="7-Day MA Deaths")
        axes[1].set_ylabel("Deaths")
        axes[1].legend(loc="upper left")
        axes[1].set_title("Daily New Deaths & 7-Day Moving Average")

        if "cases_per_100k" in sub.columns and sub["cases_per_100k"].notna().any():
            axes[2].fill_between(sub["date"], sub["cases_per_100k"].fillna(0), alpha=0.55, color="darkorange")
            axes[2].set_ylabel("Cases / 100k")
            axes[2].set_title("New Cases per 100,000 Population")
        else:
            axes[2].set_visible(False)

        for ax in axes:
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
            ax.xaxis.set_major_locator(mdates.MonthLocator(interval=4))
            plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, ha="right")

        plt.tight_layout()
        fname = out_dir / f"trend_{country.replace(' ', '_').lower()}.png"
        plt.savefig(fname, dpi=130, bbox_inches="tight")
        plt.close()
        log.info("Saved chart: %s", fname.name)


def plot_country_comparison(df: pd.DataFrame, countries: list[str], out_dir: Path):
    """Plot 7-day rolling cases per 100k comparison across major countries."""
    sns.set_theme(style="darkgrid", palette="tab10")
    sub = df[df["location"].isin(countries) & df["population"].gt(0)].sort_values("date").copy()
    if sub.empty:
        return

    sub["ma7_per_100k"] = sub["ma7_new_cases"] / sub["population"] * 100_000
    fig, ax = plt.subplots(figsize=(15, 7))
    for country, grp in sub.groupby("location"):
        ax.plot(grp["date"], grp["ma7_per_100k"], lw=1.8, label=country)

    ax.set_title("Country Comparison — 7-Day Moving Average Cases per 100,000 Population",
                 fontsize=14, fontweight="bold")
    ax.set_ylabel("7-Day MA Cases per 100k")
    ax.set_xlabel("Date")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=4))
    plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, ha="right")
    ax.legend(loc="upper right", ncol=2)
    plt.tight_layout()
    fname = out_dir / "comparison_7day_ma_per_100k.png"
    plt.savefig(fname, dpi=130, bbox_inches="tight")
    plt.close()
    log.info("Saved comparison chart: %s", fname.name)


def plot_comparison_heatmap(df: pd.DataFrame, countries: list[str], out_dir: Path):
    """Heatmap of monthly average new cases per 100k across key countries."""
    sub = df[df["location"].isin(countries) & df["cases_per_100k"].notna()].copy()
    if sub.empty:
        return

    sub["month"] = sub["date"].dt.to_period("M").dt.to_timestamp()
    pivot = sub.groupby(["location", "month"])["cases_per_100k"].mean().unstack("location").fillna(0)
    pivot.index = pivot.index.strftime("%Y-%m")

    fig, ax = plt.subplots(figsize=(18, 7))
    sns.heatmap(
        pivot.T, cmap="YlOrRd", ax=ax, linewidths=0.2, linecolor="grey",
        cbar_kws={"label": "New Cases / 100k (monthly avg)"},
    )
    ax.set_title("Monthly Average New Cases per 100,000 — Country Comparison",
                 fontsize=14, fontweight="bold")
    ax.set_xlabel("Month")
    ax.set_ylabel("")
    plt.tight_layout()
    fname = out_dir / "heatmap_country_comparison.png"
    plt.savefig(fname, dpi=130, bbox_inches="tight")
    plt.close()
    log.info("Saved heatmap: %s", fname.name)


# ─────────────────────────────────────────────────────────────────────────────
# 6. EXPORT
# ─────────────────────────────────────────────────────────────────────────────

def export_data(
    df: pd.DataFrame,
    df_weekly: pd.DataFrame,
    dq_df: pd.DataFrame,
    cv_df: pd.DataFrame,
    out_dir: Path,
):
    """Export daily CSV, weekly CSV, per-continent CSV slices, and fast Excel summary."""
    csv_path = out_dir / "covid19_cleaned_enriched.csv"
    df.to_csv(csv_path, index=False)
    log.info("Exported daily CSV: %s (%d rows)", csv_path.name, len(df))

    weekly_path = out_dir / "covid19_weekly_summary.csv"
    df_weekly.to_csv(weekly_path, index=False)
    log.info("Exported weekly CSV: %s (%d rows)", weekly_path.name, len(df_weekly))

    if "continent" in df.columns:
        cont_dir = out_dir / "by_continent"
        for cont, grp in df.groupby("continent"):
            safe = str(cont).replace("/", "_").replace(" ", "_")
            grp.to_csv(cont_dir / f"covid19_{safe}.csv", index=False)
        log.info("Exported per-continent CSVs into %s", cont_dir)

    # Compact Excel workbook (<5k rows) so openpyxl completes in ~1 second
    latest_country = (
        df.sort_values("date")
        .groupby("iso_code", as_index=False)
        .agg({
            "location": "last",
            "continent": "last",
            "date": "max",
            "population": "max",
            "total_cases_clean": "max",
            "total_deaths_clean": "max",
            "ma7_new_cases": "last",
            "ma7_new_deaths": "last",
            "cfr_pct": "last",
            "vax_coverage_pct": "max",
        })
        .sort_values("total_cases_clean", ascending=False)
    )
    top_weekly = df_weekly[df_weekly["location"].isin(COUNTRIES_OF_INTEREST)].copy()

    xlsx_path = out_dir / "covid19_summary_report.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        latest_country.to_excel(writer, sheet_name="Country_Totals", index=False)
        cv_df.to_excel(writer, sheet_name="Cross_Validation", index=False)
        dq_df.to_excel(writer, sheet_name="Data_Quality", index=False)
        top_weekly.to_excel(writer, sheet_name="Weekly_Key_Countries", index=False)
    log.info("Exported compact Excel summary: %s", xlsx_path.name)


# ─────────────────────────────────────────────────────────────────────────────
# 7. MAIN
# ─────────────────────────────────────────────────────────────────────────────

def main():
    log.info("=" * 60)
    log.info("COVID-19 Trend Analysis Pipeline — START")
    log.info("=" * 60)

    dq = DataQualityReport()

    df_raw = load_owid_data(use_local=True)
    log.info("Raw data shape: %s", df_raw.shape)

    df_clean = clean_covid_data(df_raw, dq)
    df_enriched = compute_moving_averages(df_clean)
    df_weekly = compute_weekly_summary(df_enriched)
    cv_df = cross_validate_against_source(df_raw, df_enriched)
    dq_df = dq.to_dataframe()

    export_data(df_enriched, df_weekly, dq_df, cv_df, DATA_PROC)

    dq_path = REPORTS_DIR / "data_quality_report.csv"
    dq_df.to_csv(dq_path, index=False)
    cv_path = REPORTS_DIR / "cross_validation_report.csv"
    cv_df.to_csv(cv_path, index=False)
    log.info("Saved DQ & Cross-Validation CSVs to %s", REPORTS_DIR)

    plot_country_trends(df_enriched, COUNTRIES_OF_INTEREST, CHARTS_DIR)
    plot_country_comparison(df_enriched, COMPARISON_COUNTRIES, CHARTS_DIR)
    plot_comparison_heatmap(df_enriched, COUNTRIES_OF_INTEREST, CHARTS_DIR)

    log.info("=" * 60)
    log.info("Pipeline complete.")
    log.info("=" * 60)

    return df_enriched, df_weekly, dq_df, cv_df


if __name__ == "__main__":
    df_out, df_wk, dq_out, cv_out = main()

    print("\n" + "=" * 70)
    print("TOP 13 COUNTRIES — CUMULATIVE TOTALS & VACCINATION COVERAGE")
    print("=" * 70)
    summary = (
        df_out[df_out["location"].isin(COUNTRIES_OF_INTEREST)]
        .sort_values("date")
        .groupby("location", as_index=False)
        .agg({
            "date": "max",
            "total_cases_clean": "max",
            "total_deaths_clean": "max",
            "cfr_pct": "last",
            "vax_coverage_pct": "max",
        })
        .sort_values("total_cases_clean", ascending=False)
    )
    print(summary.to_string(index=False))

    print("\n" + "=" * 70)
    print("CROSS-VALIDATION AGAINST OWID SOURCE")
    print("=" * 70)
    print(cv_out.to_string(index=False))

    print("\n" + "=" * 70)
    print("DATA QUALITY SUMMARY")
    print("=" * 70)
    print(dq_out[["rule_id", "severity", "description", "count"]].to_string(index=False))
