# COVID-19 Power BI Dashboard — Design Specification & DAX Measures
## File: powerbi/dashboard_spec.md

---

## Dashboard Architecture

```
Report Pages
├── 1. Executive Overview
├── 2. Country Trend Analysis
├── 3. Country Comparison (Multi-select)
├── 4. Geographic Map View
├── 5. US State Drill-Down
├── 6. Vaccination vs CFR Analysis
└── 7. Data Quality Monitor
```

---

## Data Model (Power BI)

Connect via **Oracle ODBC / DirectQuery** or import from cleaned CSV:

| Table | Type | Key |
|---|---|---|
| `FCT_DAILY_EPIDEMIOLOGY` | Fact | fact_sk |
| `DIM_DATE` | Dimension | date_sk |
| `DIM_LOCATION` | Dimension | location_sk |
| `DIM_DATA_SOURCE` | Dimension | source_sk |
| `MV_7DAY_MOVING_AVG` | Pre-aggregated View | — |

**Relationships:**
- `FCT_DAILY_EPIDEMIOLOGY[date_sk]` → `DIM_DATE[date_sk]` (Many:1)
- `FCT_DAILY_EPIDEMIOLOGY[location_sk]` → `DIM_LOCATION[location_sk]` (Many:1)
- `FCT_DAILY_EPIDEMIOLOGY[source_sk]` → `DIM_DATA_SOURCE[source_sk]` (Many:1)

---

## Page 1: Executive Overview

### Visuals
| Visual | Type | Fields |
|---|---|---|
| Global Totals | Card (4× KPI cards) | Total Cases, Total Deaths, Total Tests, Fully Vaccinated |
| Daily New Cases | Line + clustered bar | Date, new_cases (bar), ma7_new_cases (line) |
| CFR Over Time | Line chart | Date, cfr_pct |
| Top 10 Countries | Horizontal bar | country_name, ma7_new_cases (latest) |
| World Map | Filled map | country_name, cases_per_100k (colour saturation) |

### Slicers
- Date range picker (between)
- Continent multi-select
- Data source (OWID / JHU)

---

## Page 2: Country Trend Analysis

### Visuals
| Visual | Type | Fields |
|---|---|---|
| Country selector | Dropdown slicer | country_name |
| New Cases + 7-day MA | Line + bar combo | date, new_cases, ma7_new_cases |
| New Deaths + 7-day MA | Line + bar combo | date, new_deaths, ma7_new_deaths |
| Cumulative Cases | Area chart | date, total_cases_clean |
| Test Positivity Rate | Line chart | date, positivity_rate_pct |
| Vaccination Coverage | Area chart | date, vax_coverage_pct |
| WoW Growth % | Column chart (colour: green/red) | date, wow_growth_pct |

---

## Page 3: Country Comparison

### Visuals
| Visual | Type | Fields |
|---|---|---|
| Country multi-select | Slicer | country_name |
| Small multiples: 7-day MA | Small multiple line | country_name, date, ma7_new_cases |
| Comparison table | Matrix | country_name vs metric |
| CFR comparison | Grouped bar | country_name, cfr_pct |

---

## Page 4: Geographic Map

### Visuals
| Visual | Type | Fields |
|---|---|---|
| Choropleth map | ArcGIS / Filled map | country_name, cases_per_100k |
| Date animation | Play axis | date (weekly steps) |
| Bubble size selector | Slicer | Metric (cases/deaths/vax) |

---

## Page 5: US State Drill-Down

### Visuals
| Visual | Type | Fields |
|---|---|---|
| US map | Shape map | state_name, cases_per_100k |
| State ranking table | Table | state, ma7_new_cases, wow_growth_pct, rank |
| Trend by state | Small multiple line | state, date, ma7_new_cases |

---

## DAX Measures

```dax
-- ============================================================
-- CORE MEASURES
-- ============================================================

[Total Confirmed Cases] =
SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases])

[Total Deaths] =
SUM(FCT_DAILY_EPIDEMIOLOGY[new_deaths])

[Latest Cumulative Cases] =
CALCULATE(
    LASTNONBLANK(FCT_DAILY_EPIDEMIOLOGY[cumulative_cases], 1),
    ALLEXCEPT(FCT_DAILY_EPIDEMIOLOGY, DIM_LOCATION[country_name])
)

[Case Fatality Rate %] =
DIVIDE(
    CALCULATE(LASTNONBLANK(FCT_DAILY_EPIDEMIOLOGY[cumulative_deaths], 1)),
    CALCULATE(LASTNONBLANK(FCT_DAILY_EPIDEMIOLOGY[cumulative_cases],  1)),
    0
) * 100

-- ============================================================
-- 7-DAY MOVING AVERAGE (DAX rolling window)
-- ============================================================

[7-Day MA New Cases] =
VAR CurrentDate = MAX(DIM_DATE[full_date])
VAR WindowStart = CurrentDate - 6
RETURN
CALCULATE(
    AVERAGEX(
        FILTER(
            ALL(DIM_DATE),
            DIM_DATE[full_date] >= WindowStart &&
            DIM_DATE[full_date] <= CurrentDate
        ),
        CALCULATE(SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]))
    )
)

[7-Day MA New Deaths] =
VAR CurrentDate = MAX(DIM_DATE[full_date])
VAR WindowStart = CurrentDate - 6
RETURN
CALCULATE(
    AVERAGEX(
        FILTER(
            ALL(DIM_DATE),
            DIM_DATE[full_date] >= WindowStart &&
            DIM_DATE[full_date] <= CurrentDate
        ),
        CALCULATE(SUM(FCT_DAILY_EPIDEMIOLOGY[new_deaths]))
    )
)

-- ============================================================
-- WEEK-OVER-WEEK GROWTH %
-- ============================================================

[WoW Growth % Cases] =
VAR CurrentWeek7DayAvg =
    CALCULATE(
        AVERAGEX(
            FILTER(ALL(DIM_DATE), DIM_DATE[full_date] >= MAX(DIM_DATE[full_date]) - 6
                                   && DIM_DATE[full_date] <= MAX(DIM_DATE[full_date])),
            CALCULATE(SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]))
        )
    )
VAR PriorWeek7DayAvg =
    CALCULATE(
        AVERAGEX(
            FILTER(ALL(DIM_DATE), DIM_DATE[full_date] >= MAX(DIM_DATE[full_date]) - 13
                                   && DIM_DATE[full_date] <= MAX(DIM_DATE[full_date]) - 7),
            CALCULATE(SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]))
        )
    )
RETURN
IF(
    PriorWeek7DayAvg <> 0,
    DIVIDE(CurrentWeek7DayAvg - PriorWeek7DayAvg, PriorWeek7DayAvg) * 100,
    BLANK()
)

-- ============================================================
-- CUMULATIVE RUNNING TOTAL (DAX)
-- ============================================================

[Cumulative Cases] =
CALCULATE(
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]),
    FILTER(
        ALL(DIM_DATE),
        DIM_DATE[full_date] <= MAX(DIM_DATE[full_date])
    )
)

[Cumulative Deaths] =
CALCULATE(
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_deaths]),
    FILTER(
        ALL(DIM_DATE),
        DIM_DATE[full_date] <= MAX(DIM_DATE[full_date])
    )
)

-- ============================================================
-- CASES PER 100 000
-- ============================================================

[Cases per 100k] =
DIVIDE(
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]),
    AVERAGE(DIM_LOCATION[population]),
    0
) * 100000

[Deaths per 100k] =
DIVIDE(
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_deaths]),
    AVERAGE(DIM_LOCATION[population]),
    0
) * 100000

-- ============================================================
-- TEST POSITIVITY RATE
-- ============================================================

[Test Positivity Rate %] =
DIVIDE(
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_cases]),
    SUM(FCT_DAILY_EPIDEMIOLOGY[new_tests]),
    BLANK()
) * 100

-- ============================================================
-- VACCINATION COVERAGE
-- ============================================================

[Vax Coverage %] =
DIVIDE(
    CALCULATE(LASTNONBLANK(FCT_DAILY_EPIDEMIOLOGY[cumulative_fully_vax], 1)),
    AVERAGE(DIM_LOCATION[population]),
    0
) * 100

-- ============================================================
-- DYNAMIC TITLE for selected country / date range
-- ============================================================

[Report Title] =
"COVID-19 Trend: "
    & SELECTEDVALUE(DIM_LOCATION[country_name], "Global")
    & " — "
    & FORMAT(MIN(DIM_DATE[full_date]), "DD MMM YYYY")
    & " to "
    & FORMAT(MAX(DIM_DATE[full_date]), "DD MMM YYYY")

-- ============================================================
-- CONDITIONAL FORMATTING — Trend Band
-- ============================================================

[WoW Trend Band] =
VAR growth = [WoW Growth % Cases]
RETURN
SWITCH(
    TRUE(),
    growth >= 50, "🔴 RAPID SURGE",
    growth >= 20, "🟠 GROWING",
    growth >= 0,  "🟡 STABLE",
    growth >= -20,"🟢 DECLINING",
              "🟢 FAST DECLINE"
)
```

---

## Slicer Configuration

| Slicer | Control Type | Field | Default |
|---|---|---|---|
| Date Range | Between | DIM_DATE[full_date] | Last 365 days |
| Country | Multi-select dropdown | DIM_LOCATION[country_name] | All |
| Continent | Multi-select | DIM_LOCATION[continent] | All |
| Metric | Single-select | (Measure selector) | 7-Day MA Cases |
| Data Source | Single-select | DIM_DATA_SOURCE[source_name] | OWID |

---

## Drill-Down Hierarchy

```
Continent → Country → State/Region → City (where available)
Year → Quarter → Month → Week → Day
```

---

## Conditional Formatting Rules

| Visual | Column | Condition | Colour |
|---|---|---|---|
| WoW Growth table | wow_growth_pct | ≥ 50 | Red |
| WoW Growth table | wow_growth_pct | 20–49 | Orange |
| WoW Growth table | wow_growth_pct | 0–19 | Yellow |
| WoW Growth table | wow_growth_pct | < 0 | Green |
| Map | cases_per_100k | Gradient | White → Dark Red |
| Positivity rate | positivity_rate_pct | ≥ 10 | Red |

---

## Row-Level Security (RLS)

```dax
-- Role: Regional_Analyst
-- Users see only their assigned WHO region
[who_region] = USERPRINCIPALNAME() -- map via security table in production
```
