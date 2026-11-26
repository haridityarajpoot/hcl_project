# COVID-19 Trend Analysis — Insights Summary
## Analytical Period: 2020-01-01 to 2024-08-14 (237 Countries / Territories)

---

## 1. Global Scale & Top 10 Countries

Across 393,903 cleaned daily records (`56,477` weekly records), reconciled global totals reached **775,866,783 confirmed cases** and **7,057,132 deaths** (OWID published World total).

| Rank | Country | Cumulative Cases | Cumulative Deaths | Final CFR % | Peak Full-Vax Coverage % |
|---|---|---|---|---|---|
| 1 | United States | 103,436,829 | 1,193,165 | 1.15% | 68.18% |
| 2 | China | 99,373,219 | 122,326 | 0.12% | 89.54% |
| 3 | India | 45,041,748 | 533,623 | 1.18% | 67.18% |
| 4 | France | 38,997,490 | 167,985 | 0.43% | 78.44% |
| 5 | Germany | 38,437,756 | 174,979 | 0.46% | 76.24% |
| 6 | Brazil | 37,511,921 | 702,116 | 1.87% | 81.82% |
| 7 | South Korea | 34,571,873 | 35,934 | 0.10% | — |
| 8 | Japan | 33,803,572 | 74,694 | 0.22% | 83.40% |
| 9 | Italy | 26,781,078 | 197,307 | 0.74% | 81.21% |
| 10 | United Kingdom | 24,974,629 | 232,112 | 0.93% | 75.19% |

- The **top 3 countries (USA, China, India)** account for **31.95%** of global cumulative cases.

---

## 2. Global Wave Timeline (7-Day Moving Average Peaks)

| Wave Phase | Peak 7-Day MA Cases | Peak Cases Date | Peak 7-Day MA Deaths | Peak Deaths Date |
|---|---|---|---|---|
| **2020 H1 (Initial Wave)** | 165,371 / day | 2020-06-28 | 7,136 / day | 2020-04-19 |
| **2020 H2 (Winter Surge)** | 648,553 / day | 2020-12-20 | 12,233 / day | 2020-12-20 |
| **2021 Alpha / Delta** | 813,332 / day | 2021-04-25 | **14,811 / day** | **2021-01-24** |
| **2022 Jan Omicron** | 3,361,213 / day | 2022-01-23 | 10,918 / day | 2022-02-13 |
| **2022 Dec Wave** | **6,319,458 / day** | **2022-12-25** | 9,955 / day | 2023-02-05 |

Key observations:
- **Global mortality peaked earliest** (14,811 deaths/day 7-day MA on 2021-01-24), before mass vaccination campaigns reached scale.
- **India's Delta peak** reached a 7-day MA of **391,280 official cases/day** on **2021-05-09**.
- **Case-to-death decoupling**: Although the Dec 2022 wave had ~7.8× the daily case rate of the April 2021 Delta wave, peak 7-day MA deaths remained ~33% lower than the Jan 2021 mortality peak.

---

## 3. Speed of Spread: Days from 1,000 to 100,000 Confirmed Cases

Verified via SQL window query (`SUM(new_cases) OVER (PARTITION BY iso_code ORDER BY date ROWS UNBOUNDED PRECEDING)`):

| Country | Reached 1,000 Cases | Reached 100,000 Cases | Days (1k → 100k) |
|---|---|---|---|
| United States | 2020-03-15 | 2020-03-29 | **14** |
| Italy | 2020-03-01 | 2020-04-05 | **35** |
| Germany | 2020-03-08 | 2020-04-12 | **35** |
| United Kingdom | 2020-03-15 | 2020-04-19 | **35** |
| Brazil | 2020-03-29 | 2020-05-10 | **42** |
| India | 2020-04-05 | 2020-05-24 | **49** |
| Canada | 2020-03-29 | 2020-06-21 | **84** |
| South Africa | 2020-03-29 | 2020-06-28 | **91** |
| France | 2020-05-24 | 2020-08-30 | **98** |
| Japan | 2020-03-22 | 2020-11-01 | **224** |

> Note: OWID's consolidated WHO feed aggregates early reporting onto Sunday weekly timestamps, so milestone dates align to 7-day Sunday intervals. Japan took **224 days** (16× longer than the US) to cross 100,000 confirmed cases in 2020.

---

## 4. Vaccination Coverage vs. Case Fatality Rate (124 Countries ≥ 100k Cases)

Evaluating each country's peak reported full-vaccination coverage (`vax_coverage_pct`) against its final cumulative Case Fatality Rate (`cfr_pct`) across 124 countries with ≥ 100,000 cumulative cases and reported vaccination totals:

| Peak Vaccination Coverage Band | Countries (`n`) | Median Final CFR % | Mean Final CFR % |
|---|---|---|---|
| `< 30%` | 12 | **1.96%** | 2.03% |
| `30% – 50%` | 24 | **1.38%** | 1.73% |
| `50% – 70%` | 38 | **1.17%** | 1.41% |
| `> 70%` | 50 | **0.70%** | 0.80% |

- **Pearson correlation (`r`)** between peak vaccination coverage and final CFR across these 124 countries is **`-0.435`** (moderate negative relationship): median CFR in the `> 70%` group (`0.70%`) is **64% lower** than in the `< 30%` group (`1.96%`).

---

## 5. Reporting-Delay Artifact & Why 7-Day Moving Averages Are Essential

- In OWID's consolidated dataset, many countries (including the United States, Germany, France, and the United Kingdom) shift to **weekly Sunday batch reporting** rather than daily updates, producing artificial 0-value weekdays followed by large 7-day cumulative bars on Sundays (visible in `reports/charts/trend_united_states.png`).
- Applying a **7-day rolling average** (`pandas.rolling(7)` and Oracle `AVG() OVER (... ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`) eliminates this weekly sawtooth artifact cleanly (`max_diff = 0.0` between Python and SQL window outputs across 16,751 checked rows).

---

## 6. Key Recommendations

1. **Standardize on 7-day moving averages** (`ma7_new_cases`, `ma7_new_deaths`) for executive reporting and trend comparisons; retain raw daily values only for audit/reconciliation.
2. **Normalize cross-country comparisons per 100,000 population** (`cases_per_100k`, `deaths_per_100k`), as seen in `reports/charts/comparison_7day_ma_per_100k.png` where France's Omicron per-capita peak (>500/100k) far exceeded its absolute global rank.
3. **Track `cum_neg_revision_flag` and `day_filled_flag`** in Power BI tooltips so stakeholders understand retroactive drops (e.g., Philippines `-65,079`, Chile `-3,432` deaths) and post-May 2023 reporting cutoffs.
4. **Integrate sub-national (US state / HHS) feeds** into the existing `DIM_LOCATION.sub_region` columns and `VW_US_STATE_COMPARISON` view to enable regional early-warning alerts.
5. **Pair official CFR with testing completeness** (`positivity_rate_pct` populated on only 19.1% of country-days) before drawing conclusions across low-testing periods or countries.
