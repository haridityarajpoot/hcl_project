-- =============================================================================
-- COVID-19 TREND ANALYSIS — ORACLE SQL: ANALYTICAL QUERIES
-- File: 04_analytical_queries.sql
-- Description: Business-answering queries using window functions
-- =============================================================================

-- ============================================================
-- Q1: Top 10 Countries by 7-Day Moving Average (latest date)
-- ============================================================
SELECT *
FROM (
    SELECT
        country_name,
        continent,
        full_date,
        ma7_new_cases,
        ma7_new_deaths,
        cases_per_100k,
        RANK() OVER (ORDER BY ma7_new_cases DESC NULLS LAST) AS global_rank
    FROM mv_7day_moving_avg
    WHERE full_date = (SELECT MAX(full_date) FROM mv_7day_moving_avg WHERE sub_region IS NULL)
      AND sub_region IS NULL
)
WHERE global_rank <= 10
ORDER BY global_rank;

-- ============================================================
-- Q2: Cumulative Totals with Running Sum (Window Function)
-- ============================================================
SELECT
    country_name,
    full_date,
    new_cases,
    new_deaths,
    -- Cumulative via window function
    SUM(new_cases)  OVER (PARTITION BY country_iso3 ORDER BY full_date ROWS UNBOUNDED PRECEDING) AS cum_cases_wf,
    SUM(new_deaths) OVER (PARTITION BY country_iso3 ORDER BY full_date ROWS UNBOUNDED PRECEDING) AS cum_deaths_wf,
    -- 7-day rolling average
    ma7_new_cases,
    ma7_new_deaths,
    -- Week-over-week growth
    wow_growth_pct
FROM mv_7day_moving_avg
WHERE country_iso3 IN ('USA','GBR','IND','BRA','DEU','FRA','ITA','RUS','ESP','ZAF')
  AND sub_region IS NULL
ORDER BY country_iso3, full_date;

-- ============================================================
-- Q3: G7 Country Death Trajectory — Last 180 Days
-- ============================================================
SELECT
    country_name,
    full_date,
    new_deaths,
    ma7_new_deaths,
    cfr_pct
FROM mv_7day_moving_avg
WHERE country_iso3 IN ('USA','GBR','DEU','FRA','ITA','JPN','CAN')
  AND sub_region IS NULL
  AND full_date >= (SELECT MAX(full_date) - 180 FROM mv_7day_moving_avg WHERE sub_region IS NULL)
ORDER BY country_name, full_date;

-- ============================================================
-- Q4: Test Positivity Rate > 5% (Latest Date)
-- ============================================================
SELECT
    country_name,
    continent,
    full_date,
    positivity_rate_pct,
    new_cases,
    new_tests,
    CASE
        WHEN positivity_rate_pct >= 20 THEN 'CRITICAL'
        WHEN positivity_rate_pct >= 10 THEN 'HIGH'
        WHEN positivity_rate_pct >=  5 THEN 'ELEVATED'
        ELSE 'NORMAL'
    END AS positivity_band
FROM mv_7day_moving_avg
WHERE full_date = (SELECT MAX(full_date) FROM mv_7day_moving_avg WHERE sub_region IS NULL)
  AND positivity_rate_pct > 5
  AND sub_region IS NULL
ORDER BY positivity_rate_pct DESC;

-- ============================================================
-- Q5: US State Week-over-Week Acceleration
-- ============================================================
SELECT
    state_name,
    full_date,
    ma7_new_cases,
    wow_growth_pct,
    CASE
        WHEN wow_growth_pct >= 50  THEN 'RAPID SURGE'
        WHEN wow_growth_pct >= 20  THEN 'GROWING'
        WHEN wow_growth_pct >= 0   THEN 'STABLE'
        WHEN wow_growth_pct >= -20 THEN 'DECLINING'
        ELSE 'FAST DECLINE'
    END AS trend_label,
    rank_in_us
FROM vw_us_state_comparison
WHERE full_date = (SELECT MAX(full_date) FROM vw_us_state_comparison)
ORDER BY wow_growth_pct DESC NULLS LAST;

-- ============================================================
-- Q6: Days to go from 1,000 to 100,000 Cumulative Cases
-- ============================================================
WITH milestones AS (
    SELECT
        country_iso3,
        country_name,
        MIN(CASE WHEN running_cum_cases >= 1000   THEN full_date END) AS date_1k,
        MIN(CASE WHEN running_cum_cases >= 100000 THEN full_date END) AS date_100k,
        MIN(CASE WHEN running_cum_cases >= 1000000 THEN full_date END) AS date_1m
    FROM mv_7day_moving_avg
    WHERE sub_region IS NULL
    GROUP BY country_iso3, country_name
)
SELECT
    country_name,
    date_1k,
    date_100k,
    date_1m,
    date_100k - date_1k    AS days_1k_to_100k,
    date_1m   - date_100k  AS days_100k_to_1m
FROM milestones
WHERE date_1k IS NOT NULL
ORDER BY days_1k_to_100k ASC NULLS LAST;

-- ============================================================
-- Q7: Vaccination Coverage vs CFR Correlation View
-- ============================================================
SELECT
    country_name,
    continent,
    full_date,
    vax_coverage_pct,
    cfr_pct,
    cases_per_100k,
    -- Lag to compare vaccination level 90 days prior
    LAG(vax_coverage_pct, 90) OVER (
        PARTITION BY country_iso3 ORDER BY full_date
    ) AS vax_pct_90d_prior
FROM mv_7day_moving_avg
WHERE full_date >= DATE '2021-01-01'
  AND sub_region IS NULL
ORDER BY country_name, full_date;

-- ============================================================
-- Q8: Weekly Aggregate Summary (for executive reporting)
-- ============================================================
SELECT
    country_name,
    continent,
    TRUNC(full_date,'IW')           AS week_start_date,
    TO_NUMBER(TO_CHAR(TRUNC(full_date,'IW'),'IYYY')) AS iso_year,
    TO_NUMBER(TO_CHAR(TRUNC(full_date,'IW'),'IW'))   AS iso_week,
    SUM(new_cases)                  AS weekly_cases,
    SUM(new_deaths)                 AS weekly_deaths,
    ROUND(AVG(ma7_new_cases),2)     AS avg_7d_ma_cases,
    MAX(cumulative_cases)           AS cum_cases_eow,
    MAX(cumulative_deaths)          AS cum_deaths_eow
FROM mv_7day_moving_avg
WHERE sub_region IS NULL
GROUP BY country_name, continent, TRUNC(full_date,'IW')
ORDER BY country_name, week_start_date;
