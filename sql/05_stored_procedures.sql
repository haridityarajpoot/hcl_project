-- =============================================================================
-- COVID-19 TREND ANALYSIS — ORACLE SQL: STORED PROCEDURES & AUTOMATED ETL
-- File: 05_stored_procedures.sql
-- Description: Full ETL automation as Oracle stored procedures
-- =============================================================================

-- Audit log table (must exist before compiling PKG_COVID_ETL)
CREATE TABLE etl_audit_log (
    log_id  NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    log_ts  TIMESTAMP DEFAULT SYSTIMESTAMP,
    message VARCHAR2(2000)
);

-- ─────────────────────────────────────────────────────────────
-- PROCEDURE: PKG_COVID_ETL (Package)
-- ─────────────────────────────────────────────────────────────
CREATE OR REPLACE PACKAGE pkg_covid_etl AS
    PROCEDURE run_full_etl(p_source_code IN VARCHAR2 DEFAULT 'OWID');
    PROCEDURE fill_missing_days(p_location_sk IN NUMBER DEFAULT NULL);
    PROCEDURE recompute_rates;
    PROCEDURE refresh_mvs;
    FUNCTION  get_etl_status RETURN VARCHAR2;
END pkg_covid_etl;
/

CREATE OR REPLACE PACKAGE BODY pkg_covid_etl AS

    -- ─────────────────────────────────────
    -- Internal logging helper
    -- ─────────────────────────────────────
    PROCEDURE log_msg(p_msg IN VARCHAR2) IS
        PRAGMA AUTONOMOUS_TRANSACTION;
    BEGIN
        INSERT INTO etl_audit_log(log_ts, message)
        VALUES (SYSTIMESTAMP, p_msg);
        COMMIT;
    EXCEPTION WHEN OTHERS THEN NULL;
    END;

    -- ─────────────────────────────────────
    -- FILL MISSING DAYS per country
    -- ─────────────────────────────────────
    PROCEDURE fill_missing_days(p_location_sk IN NUMBER DEFAULT NULL) IS
        v_max_date DATE;
        v_min_date DATE;
        v_source_sk NUMBER;
    BEGIN
        SELECT source_sk INTO v_source_sk FROM dim_data_source WHERE source_code = 'OWID';

        FOR loc IN (
            SELECT location_sk, MIN(d.full_date) min_dt, MAX(d.full_date) max_dt
            FROM   fct_daily_epidemiology f
            JOIN   dim_date d ON d.date_sk = f.date_sk
            WHERE  (p_location_sk IS NULL OR f.location_sk = p_location_sk)
            GROUP BY location_sk
        ) LOOP
            -- Insert a zero-row for each missing calendar date
            INSERT INTO fct_daily_epidemiology (
                date_sk, location_sk, source_sk,
                new_cases, new_deaths,
                dq_day_filled, dq_flags
            )
            SELECT
                TO_NUMBER(TO_CHAR(full_date,'YYYYMMDD')),
                loc.location_sk,
                v_source_sk,
                0, 0,
                'Y', 'DQ-04:MISSING_DAY_FILLED'
            FROM dim_date cal
            WHERE cal.full_date BETWEEN loc.min_dt AND loc.max_dt
              AND NOT EXISTS (
                  SELECT 1 FROM fct_daily_epidemiology f2
                  WHERE  f2.date_sk     = cal.date_sk
                    AND  f2.location_sk = loc.location_sk
              );
        END LOOP;
        COMMIT;
        log_msg('fill_missing_days complete');
    END fill_missing_days;

    -- ─────────────────────────────────────
    -- RECOMPUTE RATE METRICS (Oracle MERGE)
    -- ─────────────────────────────────────
    PROCEDURE recompute_rates IS
    BEGIN
        MERGE INTO fct_daily_epidemiology f
        USING (
            SELECT location_sk, population
            FROM   dim_location
            WHERE  is_current = 'Y'
        ) l
        ON (f.location_sk = l.location_sk)
        WHEN MATCHED THEN
            UPDATE SET
                f.cfr_pct = CASE
                    WHEN NVL(f.cumulative_cases, 0) > 0
                    THEN ROUND(f.cumulative_deaths / f.cumulative_cases * 100, 4)
                    ELSE NULL
                END,
                f.cases_per_100k = CASE
                    WHEN NVL(l.population, 0) > 0
                    THEN ROUND(f.new_cases / l.population * 100000, 4)
                    ELSE NULL
                END,
                f.deaths_per_100k = CASE
                    WHEN NVL(l.population, 0) > 0
                    THEN ROUND(f.new_deaths / l.population * 100000, 4)
                    ELSE NULL
                END,
                f.update_ts = SYSTIMESTAMP;
        COMMIT;
        log_msg('recompute_rates complete');
    END recompute_rates;

    -- ─────────────────────────────────────
    -- REFRESH MATERIALIZED VIEWS
    -- ─────────────────────────────────────
    PROCEDURE refresh_mvs IS
    BEGIN
        DBMS_MVIEW.REFRESH('MV_7DAY_MOVING_AVG', 'C');
        log_msg('MV_7DAY_MOVING_AVG refreshed');
    END refresh_mvs;

    -- ─────────────────────────────────────
    -- FULL ETL ORCHESTRATION
    -- ─────────────────────────────────────
    PROCEDURE run_full_etl(p_source_code IN VARCHAR2 DEFAULT 'OWID') IS
        v_start TIMESTAMP := SYSTIMESTAMP;
        v_rows  NUMBER;
    BEGIN
        log_msg('ETL START — source: ' || p_source_code);

        -- Step 1: Upsert location dimension
        MERGE INTO dim_location tgt
        USING (
            SELECT TRIM(UPPER(raw_iso_code)) AS iso3,
                   MAX(TRIM(raw_location))   AS loc_name,
                   MAX(population_raw)       AS pop
            FROM   stg_covid_raw
            WHERE  source_code  = p_source_code
              AND  is_processed = 'N'
              AND  raw_iso_code IS NOT NULL
              AND  LENGTH(TRIM(raw_iso_code)) = 3
            GROUP BY TRIM(UPPER(raw_iso_code))
        ) src
        ON (tgt.country_iso3 = src.iso3 AND tgt.is_current = 'Y' AND tgt.sub_region_code IS NULL)
        WHEN MATCHED     THEN UPDATE SET tgt.population = NVL(src.pop, tgt.population),
                                         tgt.update_ts  = SYSDATE
        WHEN NOT MATCHED THEN INSERT(country_iso3, country_name, population, is_current)
                              VALUES(src.iso3, src.loc_name, src.pop, 'Y');
        log_msg('DIM_LOCATION upsert done');

        -- Step 2: Load fact
        INSERT INTO fct_daily_epidemiology(
            date_sk, location_sk, source_sk,
            new_cases, new_deaths, new_tests, new_vaccinations,
            cumulative_cases, cumulative_deaths,
            cfr_pct, cases_per_100k, deaths_per_100k,
            dq_neg_case_corrected, dq_flags
        )
        SELECT
            TO_NUMBER(TO_CHAR(s.report_date,'YYYYMMDD')),
            l.location_sk, ds.source_sk,
            GREATEST(NVL(s.new_cases_raw,0),0),
            GREATEST(NVL(s.new_deaths_raw,0),0),
            CASE WHEN s.new_tests_raw IS NOT NULL THEN GREATEST(s.new_tests_raw,0) END,
            CASE WHEN s.new_vaccinations_raw IS NOT NULL THEN GREATEST(s.new_vaccinations_raw,0) END,
            s.total_cases, s.total_deaths,
            CASE WHEN NVL(s.total_cases,0) > 0
                 THEN ROUND(s.total_deaths/s.total_cases*100,4) END,
            CASE WHEN NVL(l.population,0) > 0
                 THEN ROUND(GREATEST(NVL(s.new_cases_raw,0),0)/l.population*100000,4) END,
            CASE WHEN NVL(l.population,0) > 0
                 THEN ROUND(GREATEST(NVL(s.new_deaths_raw,0),0)/l.population*100000,4) END,
            CASE WHEN NVL(s.new_cases_raw,0)<0 OR NVL(s.new_deaths_raw,0)<0 THEN 'Y' ELSE 'N' END,
            s.dq_flags
        FROM stg_covid_raw s
        JOIN dim_location    l  ON l.country_iso3 = TRIM(UPPER(s.raw_iso_code)) AND l.is_current='Y' AND l.sub_region_code IS NULL
        JOIN dim_data_source ds ON ds.source_code  = s.source_code
        WHERE s.is_processed = 'N'
          AND s.source_code  = p_source_code
          AND s.report_date IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM fct_daily_epidemiology f2
              WHERE  f2.date_sk     = TO_NUMBER(TO_CHAR(s.report_date,'YYYYMMDD'))
                AND  f2.location_sk = l.location_sk
                AND  f2.source_sk   = ds.source_sk
          );

        v_rows := SQL%ROWCOUNT;
        log_msg('FCT insert: ' || v_rows || ' rows');

        -- Step 3: Mark staging processed
        UPDATE stg_covid_raw SET is_processed = 'Y' WHERE is_processed = 'N';
        COMMIT;

        -- Step 4: Fill gaps
        fill_missing_days;

        -- Step 5: Recompute rates
        recompute_rates;

        -- Step 6: Refresh MVs
        refresh_mvs;

        log_msg('ETL COMPLETE — elapsed: ' ||
            ROUND((CAST(SYSTIMESTAMP AS DATE) - CAST(v_start AS DATE)) * 86400, 1) || 's');

    EXCEPTION WHEN OTHERS THEN
        ROLLBACK;
        log_msg('ETL FAILED: ' || SQLERRM);
        RAISE;
    END run_full_etl;

    FUNCTION get_etl_status RETURN VARCHAR2 IS
        v_last VARCHAR2(500);
    BEGIN
        SELECT MAX(message) KEEP (DENSE_RANK LAST ORDER BY log_ts)
        INTO   v_last FROM etl_audit_log;
        RETURN v_last;
    END get_etl_status;

END pkg_covid_etl;
/

-- ─────────────────────────────────────────────────────────────
-- DBMS_SCHEDULER: Daily ETL job at 06:00 UTC
-- ─────────────────────────────────────────────────────────────
BEGIN
    DBMS_SCHEDULER.CREATE_JOB(
        job_name        => 'JOB_COVID_DAILY_ETL',
        job_type        => 'PLSQL_BLOCK',
        job_action      => 'BEGIN pkg_covid_etl.run_full_etl(''OWID''); END;',
        start_date      => SYSTIMESTAMP,
        repeat_interval => 'FREQ=DAILY; BYHOUR=6; BYMINUTE=0; BYSECOND=0',
        enabled         => TRUE,
        comments        => 'Daily COVID-19 ETL — OWID source'
    );
END;
/
