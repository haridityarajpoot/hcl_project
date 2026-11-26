# COVID-19 Data Quality Report
## Pipeline Run: 2026-11-26 (Live OWID Dataset)

---

## Executive Summary

| Metric | Value |
|---|---|
| Source | Our World in Data (`owid-covid-data.csv`) |
| Raw rows ingested | 429,435 (67 columns) |
| OWID aggregate / subnational rows excluded (`AGG-01`) | 34,124 (`OWID_WRL`, `OWID_EUN`, `OWID_KOS`, etc.) |
| Duplicate `(iso_code, date)` rows coalesced (`DQ-01`) | 1,408 (`TLS` East Timor, `FRO` Faroe Islands) |
| Countries / territories processed | 237 (ISO-3) |
| Date range | 2020-01-01 → 2024-08-14 |
| **Final clean daily rows** | **393,903** (44 columns) |
| **Weekly rollup rows** | **56,477** |

---

## DQ Rule Results (Observed Output: `reports/data_quality_report.csv`)

### AGG-01: OWID Pseudo-Locations Excluded
- **34,124 rows** with `iso_code` starting with `OWID_` (continent/income aggregates such as `OWID_WRL`, `OWID_EUR`, `OWID_HIC`, UK nations `OWID_ENG`/`OWID_SCT`/`OWID_WLS`/`OWID_NIR`, plus `OWID_KOS` and `OWID_CYN`) were excluded from the ISO-3 country table to prevent double-counting.
- `OWID_WRL` and `OWID_KOS` are retained during source cross-validation (`reports/cross_validation_report.csv`) to verify 100% reconciliation against global totals.

### DQ-01: Duplicate `(iso_code, date)` Rows
| Status | Count | Affected ISO-3 Codes |
|---|---|---|
| Duplicates coalesced | 1,408 | `TLS` (East Timor), `FRO` (Faroe Islands) |
| Remaining duplicates | 0 | — |
| Resolution | `.groupby(["iso_code", "date"]).first()` coalesces non-null fields across duplicate records |

### DQ-02 & DQ-03: Negative Counts & Cumulative Downward Revisions
- **Raw negative daily counts (`DQ-02`)**: `0` rows had `< 0` in `new_cases`, `new_deaths`, `new_tests`, or `new_vaccinations` in this OWID release because OWID pre-suppresses downward revisions into `NaN` on the daily change columns while keeping the lower revised value in `total_cases` / `total_deaths`.
- **Cumulative downward revisions detected (`DQ-03`)**:
  - **`total_cases` drops (`DQ-03`)**: **19** events totaling **-68,274** cases; **2** major drops > 1,000 (`DQ-03M`):
    - Philippines (`PHL`, 2023-08-20): **-65,079** cases
    - Ecuador (`ECU`, 2020-09-13): **-1,594** cases
  - **`total_deaths` drops (`DQ-03D`)**: **12** events totaling **-3,962** deaths, including:
    - Chile (`CHL`, 2023-04-02): **-3,432** deaths
    - Canada (`CAN`, 2022-06-19): **-331** deaths
    - Australia (`AUS`, 2023-07-23): **-76** deaths
    - Thailand (`THA`, 2020-11-22): **-60** deaths
    - Papua New Guinea (`PNG`, 2023-08-13): **-30** deaths
    - China (`CHN`, 2024-01-14): **-22** deaths

> [!NOTE]
> Because `new_cases` and `new_deaths` are non-negative, the warehouse's recomputed cumulative columns (`total_cases_clean`, `total_deaths_clean`) remain monotonically non-decreasing, while `cum_neg_revision_flag` records every reconciliation event.

### DQ-04: Calendar Gaps & Null Daily Reporting
| Check | Count | Notes |
|---|---|---|
| Missing calendar dates inserted (`DQ-04A`) | 0 | Continuous daily grid already present within each country's span |
| Null `new_cases` on existing rows zero-filled (`DQ-04B`) | 5,506 | E.g., post-May 2023 US CDC case-reporting end (442 days) and `TWN` vaccination-only rows (1,348 days) |

### DQ-05 & DQ-06: ISO-3 Codes & Population
- **Non-ISO-3 codes remaining (`DQ-05`)**: `0`
- **Population > 0 (`DQ-06`)**: **100.0%** non-null population coverage across all 393,903 clean rows.

---

## Column Completeness (393,903 Clean Daily Rows)

| Column | Non-Null % | Notes |
|---|---|---|
| `new_cases`, `new_deaths`, `new_tests`, `new_vaccinations` | 100.0% | Zero-filled during cleaning (`day_filled_flag` preserves reporting status) |
| `population` | 100.0% | Static demographic field |
| `cfr_pct` | 91.7% | Defined wherever `total_cases_clean > 0` |
| `median_age` | 84.3% | UN demographic indicator |
| `gdp_per_capita` | 82.2% | World Bank indicator |
| `hospital_beds_per_thousand` | 73.1% | WHO static indicator |
| `positivity_rate_pct` | 19.1% | Defined wherever `new_tests > 0` (testing reporting largely ended mid-2022) |
| `people_fully_vaccinated`, `vax_coverage_pct` | 15.1% | Sparse outside active vaccination rollouts (2021–2023) |

---

## Cross-Validation Against OWID Source (`reports/cross_validation_report.csv`)

| Scope | Source Total Cases | Pipeline Total Cases | Case Variance | Source Total Deaths | Pipeline Total Deaths | Death Variance |
|---|---|---|---|---|---|---|
| **Global (reconciled incl. Kosovo & neg revisions)** | **775,866,783** | **775,866,783** | **0.0000%** | **7,057,132** | **7,057,026** | **-0.0015%** |
| United States | 103,436,829 | 103,436,829 | 0.0000% | 1,193,165 | 1,193,165 | 0.0000% |
| China | 99,373,219 | 99,373,219 | 0.0000% | 122,304 | 122,326 | +0.0180% |
| India | 45,041,748 | 45,041,748 | 0.0000% | 533,623 | 533,623 | 0.0000% |
| France | 38,997,490 | 38,997,490 | 0.0000% | 168,091 | 167,985 | -0.0631% |
| Germany | 38,437,756 | 38,437,756 | 0.0000% | 174,979 | 174,979 | 0.0000% |
| Brazil | 37,511,921 | 37,511,921 | 0.0000% | 702,116 | 702,116 | 0.0000% |
| Japan | 33,803,572 | 33,803,572 | 0.0000% | 74,694 | 74,694 | 0.0000% |
| Italy | 26,781,078 | 26,781,078 | 0.0000% | 197,307 | 197,307 | 0.0000% |
| United Kingdom | 24,974,629 | 24,974,629 | 0.0000% | 232,112 | 232,112 | 0.0000% |
| Russia | 24,268,728 | 24,268,728 | 0.0000% | 403,188 | 403,188 | 0.0000% |
| Australia | 11,861,161 | 11,861,161 | 0.0000% | 25,236 | 25,312 | +0.3012% |
| Canada | 4,819,055 | 4,819,055 | 0.0000% | 55,282 | 55,613 | +0.5987% |
| South Africa | 4,072,765 | 4,072,765 | 0.0000% | 102,595 | 102,595 | 0.0000% |

> [!IMPORTANT]
> Global cases reconcile with **0.0000% variance** (`775,866,783`) once Kosovo (`274,279`) and cumulative downward revisions (`-68,274`) are accounted for. Small death variances in Canada (`+331`), Australia (`+76`), China (`+22`), and France (`-106`) reflect OWID's retroactive cumulative adjustments vs. clipped daily series.

---

## Recommendations

1. **Always chart the 7-day moving average** (`ma7_new_cases`, `ma7_new_deaths`) alongside daily bars: OWID's WHO-sourced post-2022 feed batches weekly updates onto Sundays, creating sharp 7-day spikes on raw bars.
2. **Filter `day_filled_flag = 0` or inspect `positivity_rate_pct` coverage** before comparing positivity across regions — raw `new_tests` is populated on only 19.1% of country-days overall.
3. **Use `total_cases_clean` / `SQL SUM() OVER (...)`** for monotonic time-series modeling and flag `cum_neg_revision_flag = 1` in audit views.
