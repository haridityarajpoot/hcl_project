-- =============================================================================
-- COVID-19 TREND ANALYSIS — ORACLE SQL: DATE DIMENSION POPULATION
-- File: 02_load_dim_date.sql
-- Description: Populates DIM_DATE from 2019-12-01 to 2030-12-31
-- =============================================================================

DECLARE
    v_start_date  DATE := DATE '2019-12-01';
    v_end_date    DATE := DATE '2030-12-31';
    v_curr_date   DATE;
BEGIN
    v_curr_date := v_start_date;
    LOOP
        EXIT WHEN v_curr_date > v_end_date;
        INSERT INTO dim_date (
            date_sk, full_date, day_of_week, day_name, day_of_month,
            day_of_year, week_of_year, iso_week, month_num, month_name,
            quarter_num, year_num, is_weekend, fiscal_year
        ) VALUES (
            TO_NUMBER(TO_CHAR(v_curr_date,'YYYYMMDD')),
            v_curr_date,
            TO_NUMBER(TO_CHAR(v_curr_date,'D')),
            TO_CHAR(v_curr_date,'FMDay'),
            TO_NUMBER(TO_CHAR(v_curr_date,'DD')),
            TO_NUMBER(TO_CHAR(v_curr_date,'DDD')),
            TO_NUMBER(TO_CHAR(v_curr_date,'WW')),
            TO_NUMBER(TO_CHAR(v_curr_date,'IW')),
            TO_NUMBER(TO_CHAR(v_curr_date,'MM')),
            TO_CHAR(v_curr_date,'FMMonth'),
            TO_NUMBER(TO_CHAR(v_curr_date,'Q')),
            TO_NUMBER(TO_CHAR(v_curr_date,'YYYY')),
            CASE WHEN TO_NUMBER(TO_CHAR(v_curr_date,'D')) IN (1,7) THEN 'Y' ELSE 'N' END,
            TO_NUMBER(TO_CHAR(v_curr_date,'YYYY'))
        );
        v_curr_date := v_curr_date + 1;
    END LOOP;
    COMMIT;
    DBMS_OUTPUT.PUT_LINE('DIM_DATE populated: ' ||
        TO_CHAR(v_start_date,'YYYY-MM-DD') || ' to ' ||
        TO_CHAR(v_end_date,'YYYY-MM-DD'));
END;
/
