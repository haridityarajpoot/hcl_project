-- =============================================================================
-- COVID-19 TREND ANALYSIS — ORACLE SQL: ETL LOAD & TRANSFORM
-- File: 03_etl_load_transform.sql
-- Description: Moves data from STG_COVID_RAW → DIM_LOCATION → FCT_DAILY_EPIDEMIOLOGY
-- =============================================================================

-- -------------------------
-- STEP 1: Upsert DIM_LOCATION from staging
-- -------------------------
MERGE INTO dim_location tgt
USING (
    SELECT
        TRIM(UPPER(raw_iso_code))   AS country_iso3,
        MAX(TRIM(raw_location))     AS country_name,
        MAX(population_raw)         AS population
    FROM stg_covid_raw
    WHERE is_processed = 'N'
      AND raw_iso_code IS NOT NULL
      AND LENGTH(TRIM(raw_iso_code)) = 3   -- ISO-3 only; skip aggregates like OWID_WRL
    GROUP BY TRIM(UPPER(raw_iso_code))
) src
ON (tgt.country_iso3 = src.country_iso3 AND tgt.is_current = 'Y' AND tgt.sub_region_code IS NULL)
WHEN MATCHED THEN
    UPDATE SET tgt.population = NVL(src.population, tgt.population),
               tgt.update_ts  = SYSDATE
WHEN NOT MATCHED THEN
    INSERT (country_iso3, country_name, population, is_current)
    VALUES (src.country_iso3, src.country_name, src.population, 'Y');

COMMIT;

-- -------------------------
-- STEP 2: Insert into FCT_DAILY_EPIDEMIOLOGY (with DQ corrections)
-- -------------------------
INSERT INTO fct_daily_epidemiology (
    date_sk, location_sk, source_sk,
    new_cases, new_deaths, new_tests, new_vaccinations,
    new_people_vaccinated, new_people_fully_vax,
    cumulative_cases, cumulative_deaths, cumulative_tests, cumulative_vaccinations,
    cfr_pct, positivity_rate_pct, cases_per_100k, deaths_per_100k, vax_coverage_pct,
    dq_neg_case_corrected, dq_flags
)
SELECT
    TO_NUMBER(TO_CHAR(s.report_date,'YYYYMMDD'))  AS date_sk,
    l.location_sk,
    ds.source_sk,
    -- Clip negative corrections to 0 and preserve NULLs for optional series
    GREATEST(NVL(s.new_cases_raw, 0), 0)           AS new_cases,
    GREATEST(NVL(s.new_deaths_raw, 0), 0)          AS new_deaths,
    CASE WHEN s.new_tests_raw IS NOT NULL
         THEN GREATEST(s.new_tests_raw, 0) END     AS new_tests,
    CASE WHEN s.new_vaccinations_raw IS NOT NULL
         THEN GREATEST(s.new_vaccinations_raw, 0) END AS new_vaccinations,
    NULL                                            AS new_people_vaccinated,
    NULL                                            AS new_people_fully_vax,
    s.total_cases,
    s.total_deaths,
    s.total_tests,
    s.total_vaccinations,
    -- CFR
    CASE WHEN NVL(s.total_cases,0) > 0
         THEN ROUND(s.total_deaths / s.total_cases * 100, 4) END AS cfr_pct,
    -- Positivity rate
    CASE WHEN NVL(s.new_tests_raw,0) > 0
         THEN ROUND(GREATEST(NVL(s.new_cases_raw,0),0) / s.new_tests_raw * 100, 4) END AS positivity_rate_pct,
    -- Per-100k
    CASE WHEN NVL(l.population,0) > 0
         THEN ROUND(GREATEST(NVL(s.new_cases_raw,0),0) / l.population * 100000, 4) END AS cases_per_100k,
    CASE WHEN NVL(l.population,0) > 0
         THEN ROUND(GREATEST(NVL(s.new_deaths_raw,0),0) / l.population * 100000, 4) END AS deaths_per_100k,
    -- Vaccination coverage
    CASE WHEN NVL(l.population,0) > 0 AND s.people_fully_vax IS NOT NULL
         THEN ROUND(s.people_fully_vax / l.population * 100, 4) END AS vax_coverage_pct,
    -- DQ flag: was the daily count negative before correction?
    CASE WHEN NVL(s.new_cases_raw,0) < 0 OR NVL(s.new_deaths_raw,0) < 0 THEN 'Y' ELSE 'N' END,
    s.dq_flags
FROM stg_covid_raw s
JOIN dim_location    l  ON l.country_iso3 = TRIM(UPPER(s.raw_iso_code)) AND l.is_current = 'Y' AND l.sub_region_code IS NULL
JOIN dim_data_source ds ON ds.source_code  = s.source_code
WHERE s.is_processed = 'N'
  AND s.report_date IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM fct_daily_epidemiology f2
      WHERE f2.date_sk     = TO_NUMBER(TO_CHAR(s.report_date,'YYYYMMDD'))
        AND f2.location_sk = l.location_sk
        AND f2.source_sk   = ds.source_sk
  );

-- -------------------------
-- STEP 3: Mark staging rows as processed
-- -------------------------
UPDATE stg_covid_raw SET is_processed = 'Y', load_ts = SYSTIMESTAMP
WHERE is_processed = 'N';

COMMIT;

-- -------------------------
-- STEP 4: Refresh materialized view
-- -------------------------
BEGIN
    DBMS_MVIEW.REFRESH('MV_7DAY_MOVING_AVG', 'C');
    DBMS_OUTPUT.PUT_LINE('MV refresh complete: ' || TO_CHAR(SYSTIMESTAMP,'YYYY-MM-DD HH24:MI:SS'));
END;
/
