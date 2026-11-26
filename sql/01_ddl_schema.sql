-- =============================================================================
-- COVID-19 TREND ANALYSIS — ORACLE SQL DDL
-- File: 01_ddl_schema.sql
-- Description: Star-schema tables for the COVID-19 Data Warehouse
-- Author: COVID Analytics Team
-- Date: 2026-11-26
-- =============================================================================

-- -------------------------
-- DROP existing objects (run only during initial setup)
-- -------------------------
BEGIN
  FOR mv IN (SELECT mview_name FROM user_mviews WHERE mview_name = 'MV_7DAY_MOVING_AVG') LOOP
    EXECUTE IMMEDIATE 'DROP MATERIALIZED VIEW ' || mv.mview_name;
  END LOOP;
  FOR t IN (SELECT table_name FROM user_tables WHERE table_name IN (
    'FCT_DAILY_EPIDEMIOLOGY','DIM_LOCATION','DIM_DATE','DIM_DATA_SOURCE','STG_COVID_RAW','ETL_AUDIT_LOG'
  )) LOOP
    EXECUTE IMMEDIATE 'DROP TABLE ' || t.table_name || ' CASCADE CONSTRAINTS';
  END LOOP;
  FOR s IN (SELECT sequence_name FROM user_sequences WHERE sequence_name IN (
    'SEQ_LOCATION_SK','SEQ_DATE_SK','SEQ_SOURCE_SK','SEQ_FACT_SK'
  )) LOOP
    EXECUTE IMMEDIATE 'DROP SEQUENCE ' || s.sequence_name;
  END LOOP;
END;
/

-- -------------------------
-- SEQUENCE for surrogate keys
-- -------------------------
CREATE SEQUENCE seq_location_sk  START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE;
CREATE SEQUENCE seq_date_sk      START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE;
CREATE SEQUENCE seq_source_sk    START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE;
CREATE SEQUENCE seq_fact_sk      START WITH 1 INCREMENT BY 1 NOCACHE NOCYCLE;

-- =============================================================================
-- DIMENSION: DIM_LOCATION
-- =============================================================================
CREATE TABLE dim_location (
    location_sk         NUMBER          DEFAULT seq_location_sk.NEXTVAL PRIMARY KEY,
    country_iso3        CHAR(3)         NOT NULL,
    country_iso2        CHAR(2),
    country_name        VARCHAR2(120)   NOT NULL,
    continent           VARCHAR2(60),
    who_region          VARCHAR2(60),
    sub_region          VARCHAR2(120),   -- e.g. US State
    sub_region_code     VARCHAR2(10),    -- e.g. FIPS code for US states
    latitude            NUMBER(9,6),
    longitude           NUMBER(9,6),
    population          NUMBER(15),
    population_density  NUMBER(10,2),    -- persons per km²
    median_age          NUMBER(5,1),
    gdp_per_capita      NUMBER(12,2),
    hospital_beds_per_1k NUMBER(6,2),
    effective_start_dt  DATE            DEFAULT SYSDATE,
    effective_end_dt    DATE,
    update_ts           DATE,
    is_current          CHAR(1)         DEFAULT 'Y',
    CONSTRAINT chk_location_current CHECK (is_current IN ('Y','N'))
);

COMMENT ON TABLE dim_location IS 'Slowly Changing Dimension (Type 2) for geographic hierarchy';
CREATE UNIQUE INDEX idx_dim_loc_iso3 ON dim_location(country_iso3, sub_region_code, is_current);

-- =============================================================================
-- DIMENSION: DIM_DATE
-- =============================================================================
CREATE TABLE dim_date (
    date_sk         NUMBER          PRIMARY KEY,  -- format YYYYMMDD as integer
    full_date       DATE            NOT NULL,
    day_of_week     NUMBER(1)       NOT NULL,     -- 1=Sunday … 7=Saturday
    day_name        VARCHAR2(10)    NOT NULL,
    day_of_month    NUMBER(2)       NOT NULL,
    day_of_year     NUMBER(3)       NOT NULL,
    week_of_year    NUMBER(2)       NOT NULL,
    iso_week        NUMBER(2)       NOT NULL,
    month_num       NUMBER(2)       NOT NULL,
    month_name      VARCHAR2(10)    NOT NULL,
    quarter_num     NUMBER(1)       NOT NULL,
    year_num        NUMBER(4)       NOT NULL,
    is_weekend      CHAR(1)         NOT NULL,
    fiscal_year     NUMBER(4),
    CONSTRAINT chk_date_weekend CHECK (is_weekend IN ('Y','N'))
);

COMMENT ON TABLE dim_date IS 'Date dimension — pre-populated 2019-12-01 to 2030-12-31';
CREATE UNIQUE INDEX idx_dim_date_full ON dim_date(full_date);

-- =============================================================================
-- DIMENSION: DIM_DATA_SOURCE
-- =============================================================================
CREATE TABLE dim_data_source (
    source_sk       NUMBER          DEFAULT seq_source_sk.NEXTVAL PRIMARY KEY,
    source_code     VARCHAR2(20)    NOT NULL UNIQUE,
    source_name     VARCHAR2(120)   NOT NULL,
    source_url      VARCHAR2(500),
    update_frequency VARCHAR2(30),
    last_refreshed  TIMESTAMP,
    notes           VARCHAR2(1000)
);

INSERT INTO dim_data_source(source_code, source_name, source_url, update_frequency)
VALUES ('OWID','Our World in Data',
        'https://raw.githubusercontent.com/owid/covid-19-data/master/public/data/owid-covid-data.csv',
        'DAILY');
INSERT INTO dim_data_source(source_code, source_name, source_url, update_frequency)
VALUES ('JHU','Johns Hopkins CSSE',
        'https://github.com/CSSEGISandData/COVID-19/tree/master/csse_covid_19_data',
        'DAILY');
COMMIT;

-- =============================================================================
-- STAGING TABLE: STG_COVID_RAW
-- =============================================================================
CREATE TABLE stg_covid_raw (
    stg_id              NUMBER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_code         VARCHAR2(20),
    raw_location        VARCHAR2(120),
    raw_iso_code        VARCHAR2(10),
    report_date         DATE,
    total_cases         NUMBER(15),
    total_deaths        NUMBER(15),
    total_tests         NUMBER(15),
    total_vaccinations  NUMBER(15),
    people_vaccinated   NUMBER(15),
    people_fully_vax    NUMBER(15),
    new_cases_raw       NUMBER(15),
    new_deaths_raw      NUMBER(15),
    new_tests_raw       NUMBER(15),
    new_vaccinations_raw NUMBER(15),
    population_raw      NUMBER(15),
    load_ts             TIMESTAMP       DEFAULT SYSTIMESTAMP,
    is_processed        CHAR(1)         DEFAULT 'N',
    dq_flags            VARCHAR2(500)   -- pipe-delimited DQ error codes
);

CREATE INDEX idx_stg_date_loc ON stg_covid_raw(report_date, raw_iso_code);
CREATE INDEX idx_stg_processed ON stg_covid_raw(is_processed);

-- =============================================================================
-- FACT TABLE: FCT_DAILY_EPIDEMIOLOGY
-- =============================================================================
CREATE TABLE fct_daily_epidemiology (
    fact_sk                 NUMBER          DEFAULT seq_fact_sk.NEXTVAL PRIMARY KEY,
    date_sk                 NUMBER          NOT NULL,
    location_sk             NUMBER          NOT NULL,
    source_sk               NUMBER          NOT NULL,

    -- Raw corrected daily counts
    new_cases               NUMBER(15)      DEFAULT 0,
    new_deaths              NUMBER(15)      DEFAULT 0,
    new_tests               NUMBER(15),
    new_vaccinations        NUMBER(15),
    new_people_vaccinated   NUMBER(15),
    new_people_fully_vax    NUMBER(15),

    -- Cumulative (maintained via window functions / ETL)
    cumulative_cases        NUMBER(15),
    cumulative_deaths       NUMBER(15),
    cumulative_tests        NUMBER(15),
    cumulative_vaccinations NUMBER(15),
    cumulative_fully_vax    NUMBER(15),

    -- Pre-computed rate metrics
    cfr_pct                 NUMBER(8,4),    -- Case Fatality Rate %
    positivity_rate_pct     NUMBER(8,4),
    cases_per_100k          NUMBER(12,4),
    deaths_per_100k         NUMBER(12,4),
    vax_coverage_pct        NUMBER(8,4),

    -- Data quality flags
    dq_neg_case_corrected   CHAR(1)  DEFAULT 'N',
    dq_day_filled           CHAR(1)  DEFAULT 'N',   -- missing day filled
    dq_flags                VARCHAR2(500),

    -- Audit columns
    load_ts                 TIMESTAMP       DEFAULT SYSTIMESTAMP,
    update_ts               TIMESTAMP,

    CONSTRAINT fk_fact_date     FOREIGN KEY (date_sk)     REFERENCES dim_date(date_sk),
    CONSTRAINT fk_fact_location FOREIGN KEY (location_sk) REFERENCES dim_location(location_sk),
    CONSTRAINT fk_fact_source   FOREIGN KEY (source_sk)   REFERENCES dim_data_source(source_sk),
    CONSTRAINT chk_new_cases    CHECK (new_cases >= 0),
    CONSTRAINT chk_new_deaths   CHECK (new_deaths >= 0),
    CONSTRAINT uq_fact          UNIQUE (date_sk, location_sk, source_sk)
);

CREATE INDEX idx_fct_date        ON fct_daily_epidemiology(date_sk);
CREATE INDEX idx_fct_location    ON fct_daily_epidemiology(location_sk);
CREATE INDEX idx_fct_date_loc    ON fct_daily_epidemiology(date_sk, location_sk);

-- =============================================================================
-- MATERIALIZED VIEW: MV_7DAY_MOVING_AVG
-- =============================================================================
CREATE MATERIALIZED VIEW mv_7day_moving_avg
BUILD IMMEDIATE
REFRESH COMPLETE ON DEMAND
AS
WITH base_metrics AS (
    SELECT
        f.date_sk,
        f.location_sk,
        d.full_date,
        l.country_iso3,
        l.country_name,
        l.continent,
        l.sub_region,
        l.sub_region_code,
        f.new_cases,
        f.new_deaths,
        f.new_tests,
        f.cumulative_cases,
        f.cumulative_deaths,
        -- 7-day rolling average
        ROUND(AVG(f.new_cases) OVER (
            PARTITION BY f.location_sk
            ORDER BY f.date_sk
            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ), 2) AS ma7_new_cases,
        ROUND(AVG(f.new_deaths) OVER (
            PARTITION BY f.location_sk
            ORDER BY f.date_sk
            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ), 2) AS ma7_new_deaths,
        -- Prior-week 7-day rolling average (days t-13 .. t-7)
        AVG(f.new_cases) OVER (
            PARTITION BY f.location_sk
            ORDER BY f.date_sk
            ROWS BETWEEN 13 PRECEDING AND 7 PRECEDING
        ) AS prev_ma7_new_cases,
        -- 14-day rolling average
        ROUND(AVG(f.new_cases) OVER (
            PARTITION BY f.location_sk
            ORDER BY f.date_sk
            ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
        ), 2) AS ma14_new_cases,
        f.cfr_pct,
        f.positivity_rate_pct,
        f.cases_per_100k,
        f.deaths_per_100k,
        f.vax_coverage_pct,
        -- Cumulative running sums (recalculated for correctness)
        SUM(f.new_cases) OVER (
            PARTITION BY f.location_sk ORDER BY f.date_sk
            ROWS UNBOUNDED PRECEDING
        ) AS running_cum_cases,
        SUM(f.new_deaths) OVER (
            PARTITION BY f.location_sk ORDER BY f.date_sk
            ROWS UNBOUNDED PRECEDING
        ) AS running_cum_deaths
    FROM fct_daily_epidemiology f
    JOIN dim_date     d ON d.date_sk     = f.date_sk
    JOIN dim_location l ON l.location_sk = f.location_sk
)
SELECT
    date_sk,
    full_date,
    country_iso3,
    country_name,
    continent,
    sub_region,
    sub_region_code,
    new_cases,
    new_deaths,
    new_tests,
    cumulative_cases,
    cumulative_deaths,
    ma7_new_cases,
    ma7_new_deaths,
    ma14_new_cases,
    ROUND((ma7_new_cases / NULLIF(prev_ma7_new_cases, 0) - 1) * 100, 2) AS wow_growth_pct,
    cfr_pct,
    positivity_rate_pct,
    cases_per_100k,
    deaths_per_100k,
    vax_coverage_pct,
    running_cum_cases,
    running_cum_deaths,
    -- Rank within continent by 7-day MA (computed cleanly over pre-computed ma7_new_cases)
    RANK() OVER (
        PARTITION BY continent, date_sk
        ORDER BY ma7_new_cases DESC NULLS LAST
    ) AS rank_in_continent
FROM base_metrics;

-- =============================================================================
-- VIEW: VW_COUNTRY_COMPARISON
-- =============================================================================
CREATE OR REPLACE VIEW vw_country_comparison AS
SELECT
    country_iso3,
    country_name,
    continent,
    full_date,
    new_cases,
    new_deaths,
    ma7_new_cases,
    ma7_new_deaths,
    wow_growth_pct,
    cumulative_cases,
    cumulative_deaths,
    cfr_pct,
    cases_per_100k,
    vax_coverage_pct,
    rank_in_continent
FROM mv_7day_moving_avg
WHERE sub_region IS NULL   -- country-level only
WITH READ ONLY;

-- =============================================================================
-- VIEW: VW_US_STATE_COMPARISON
-- =============================================================================
CREATE OR REPLACE VIEW vw_us_state_comparison AS
SELECT
    sub_region          AS state_name,
    sub_region_code     AS fips_code,
    full_date,
    new_cases,
    new_deaths,
    ma7_new_cases,
    ma7_new_deaths,
    wow_growth_pct,
    cumulative_cases,
    cumulative_deaths,
    cases_per_100k,
    deaths_per_100k,
    vax_coverage_pct,
    RANK() OVER (PARTITION BY full_date ORDER BY ma7_new_cases DESC) AS rank_in_us
FROM mv_7day_moving_avg
WHERE country_iso3 = 'USA'
  AND sub_region IS NOT NULL
WITH READ ONLY;

COMMIT;
