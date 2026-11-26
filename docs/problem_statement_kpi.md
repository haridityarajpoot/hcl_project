# COVID-19 / Disease Trend Analysis
## Problem Statement & KPI Definitions

---

## 1. Problem Statement

The COVID-19 pandemic generated an unprecedented volume of daily epidemiological data reported across 200+ countries over three-plus years. Raw data from sources such as Johns Hopkins CSSE, Our World in Data (OWID), and WHO suffers from:

- **Negative corrections** (retroactive downward revisions that break cumulative counts)
- **Missing days** due to weekend/holiday reporting lags
- **Inconsistent country/region naming** across data sources
- **Duplicate rows** when files are re-released with corrections
- **Delayed reporting spikes** that distort true daily trends

Without a clean, versioned analytical store and standardised KPIs, decision-makers cannot reliably compare infection trajectories across countries or states, assess healthcare-system load, or evaluate intervention effectiveness.

**Goal:** Build an end-to-end analytical pipeline that ingests raw COVID-19 data, applies rigorous data-quality cleaning, loads it into a star-schema Oracle data warehouse, and surfaces interactive trend and geographic dashboards in Power BI.

---

## 2. Scope

| Dimension | In-Scope |
|---|---|
| Data sources | OWID CSV, Johns Hopkins CSSE GitHub CSV |
| Granularity | Country/State + Date (daily) |
| Metrics | Cases, Deaths, Tests, Vaccinations |
| Geography | Global – country level; US – state level |
| Time range | 2020-01-01 → latest available |
| Visualisation | Power BI .pbix with slicers and drill-down |

---

## 3. KPI Definitions

### 3.1 Volume Metrics

| KPI | Formula | Grain | Notes |
|---|---|---|---|
| **Daily New Cases** | `confirmed_today − confirmed_yesterday` | Country/State × Day | Clipped to 0 for negative corrections |
| **Daily New Deaths** | `deaths_today − deaths_yesterday` | Country/State × Day | Clipped to 0 |
| **Daily New Tests** | `tests_today − tests_yesterday` | Country/State × Day | Available only where reported |
| **Daily New Vaccinations** | `vax_today − vax_yesterday` | Country/State × Day | First + second dose separate |

### 3.2 Moving-Average Metrics

| KPI | Formula | Window |
|---|---|---|
| **7-Day MA Cases** | `AVG(daily_new_cases) OVER (last 7 days)` | Rolling 7 calendar days |
| **7-Day MA Deaths** | `AVG(daily_new_deaths) OVER (last 7 days)` | Rolling 7 calendar days |
| **14-Day MA Cases** | Rolling 14-day average | For smoothing reporting bursts |

### 3.3 Cumulative Metrics

| KPI | Formula |
|---|---|
| **Cumulative Confirmed** | Running SUM of daily new cases |
| **Cumulative Deaths** | Running SUM of daily new deaths |
| **Cumulative Tests** | Running SUM of daily new tests |
| **Cumulative Vaccinations** | Running SUM of daily new vaccinations |

### 3.4 Rate Metrics

| KPI | Formula | Denominator |
|---|---|---|
| **Case Fatality Rate (CFR)** | `cumulative_deaths / cumulative_confirmed × 100` | Per country per day |
| **Test Positivity Rate** | `daily_new_cases / daily_new_tests × 100` | Per country per day |
| **Cases per 100 k** | `daily_new_cases / population × 100 000` | Population from dimension table |
| **Deaths per 100 k** | `daily_new_deaths / population × 100 000` | Population from dimension table |
| **Vaccination Coverage %** | `people_fully_vaccinated / population × 100` | Per country per day |
| **Doubling Time (days)** | `LN(2) / LN(1 + 7-day growth rate)` | Rolling 7-day window |

### 3.5 Comparison Metrics

| KPI | Purpose |
|---|---|
| **Rank by 7-Day MA Cases** | League-table comparison across countries |
| **Week-over-Week (WoW) Growth %** | Detect acceleration or deceleration |
| **Excess Mortality Index** | Actual deaths vs. historical baseline (where available) |

---

## 4. Data-Quality Acceptance Criteria

| Rule ID | Rule Description | Severity |
|---|---|---|
| DQ-01 | No duplicate (country, date) pairs in fact table | CRITICAL |
| DQ-02 | Daily new values ≥ 0 (negative corrections flagged, zeroed) | CRITICAL |
| DQ-03 | Cumulative values monotonically non-decreasing after correction | HIGH |
| DQ-04 | Date gaps ≤ 1 day (missing days filled by forward-fill or interpolation) | HIGH |
| DQ-05 | Country ISO-3 code present and valid | HIGH |
| DQ-06 | Population > 0 for all dimension rows | MEDIUM |
| DQ-07 | 7-Day MA null only for first 6 days of each series | LOW |

---

## 5. Business Questions Answered by the Dashboard

1. Which 10 countries have the highest 7-day rolling average of new cases today?
2. How does the trajectory of daily new deaths compare across G7 nations over the last 180 days?
3. What is the current test positivity rate by country, and where does it exceed 5 %?
4. Which states in the US are showing week-over-week acceleration?
5. What is the cumulative vaccine coverage vs. CFR correlation at country level?
6. How many days did it take each country to go from 1 000 to 100 000 confirmed cases?
