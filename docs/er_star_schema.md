# ER & Star-Schema Data Model — COVID-19 Data Warehouse

## Visual Diagram

See rendered PNG: [er_star_schema.png](../reports/charts/er_star_schema.png)

```mermaid
erDiagram
    DIM_DATE {
        NUMBER date_sk PK
        DATE full_date
        NUMBER day_of_week
        VARCHAR2 day_name
        NUMBER day_of_month
        NUMBER month_num
        VARCHAR2 month_name
        NUMBER quarter_num
        NUMBER year_num
        CHAR is_weekend
        NUMBER fiscal_year
    }

    DIM_LOCATION {
        NUMBER location_sk PK
        CHAR country_iso3
        CHAR country_iso2
        VARCHAR2 country_name
        VARCHAR2 continent
        VARCHAR2 who_region
        VARCHAR2 sub_region
        VARCHAR2 sub_region_code
        NUMBER population
        NUMBER population_density
        NUMBER median_age
        NUMBER gdp_per_capita
        NUMBER hospital_beds_per_1k
        CHAR is_current
    }

    DIM_DATA_SOURCE {
        NUMBER source_sk PK
        VARCHAR2 source_code
        VARCHAR2 source_name
        VARCHAR2 source_url
        VARCHAR2 update_frequency
        TIMESTAMP last_refreshed
    }

    FCT_DAILY_EPIDEMIOLOGY {
        NUMBER fact_sk PK
        NUMBER date_sk FK
        NUMBER location_sk FK
        NUMBER source_sk FK
        NUMBER new_cases
        NUMBER new_deaths
        NUMBER new_tests
        NUMBER new_vaccinations
        NUMBER cumulative_cases
        NUMBER cumulative_deaths
        NUMBER cfr_pct
        NUMBER positivity_rate_pct
        NUMBER cases_per_100k
        NUMBER deaths_per_100k
        NUMBER vax_coverage_pct
        CHAR dq_neg_case_corrected
        CHAR dq_day_filled
        TIMESTAMP load_ts
    }

    STG_COVID_RAW {
        NUMBER stg_id PK
        VARCHAR2 source_code
        DATE report_date
        VARCHAR2 raw_iso_code
        NUMBER new_cases_raw
        NUMBER new_deaths_raw
        NUMBER total_cases
        NUMBER total_deaths
        CHAR is_processed
        VARCHAR2 dq_flags
    }

    DIM_DATE ||--o{ FCT_DAILY_EPIDEMIOLOGY : "date_sk"
    DIM_LOCATION ||--o{ FCT_DAILY_EPIDEMIOLOGY : "location_sk"
    DIM_DATA_SOURCE ||--o{ FCT_DAILY_EPIDEMIOLOGY : "source_sk"
    STG_COVID_RAW }o--|| FCT_DAILY_EPIDEMIOLOGY : "ETL loads"
```

## Grain & Schema Notes
- **Fact Grain**: One row per `(date_sk, location_sk, source_sk)` — daily country (or US state) epidemiological snapshot.
- **SCD Type 2 Support**: `DIM_LOCATION` tracks `effective_start_dt`, `effective_end_dt`, `is_current` for geographic hierarchy/population updates.
- **Window Analytics Layer**: `MV_7DAY_MOVING_AVG` pre-computes 7-day / 14-day rolling averages, week-over-week growth %, running cumulative totals (`SUM() OVER (ROWS UNBOUNDED PRECEDING)`), and continent rankings (`RANK() OVER`).
