# Examplastatin: Medicaid prescriptions by state

Invented example. Not real drug data.

Answer: of 8 states shown, California is highest in quarter 4 (4,700 prescriptions).

- Unit: prescriptions per state per quarter
- Source: CMS State Drug Utilization Data
- Data as of: [snapshot date]
- Licence: CC BY 4.0
- Data file: [states.json](states.json)

| State | Q1 | Q2 | Q3 | Q4 |
|---|---|---|---|---|
| California | 4,120 | 4,310 | 4,480 | 4,700 |
| Florida | 1,210 | 1,190 | 1,302 | 1,288 |
| Illinois | 980 | 1,020 | 1,075 | 1,130 |
| Montana | 41 | hidden (under 11) | 52 | 58 |
| New York | 2,980 | 3,050 | 3,190 | 3,260 |
| Ohio | 1,540 | 1,610 | 1,580 | 1,702 |
| Texas | 1,890 | 1,930 | 2,010 | 2,080 |
| Vermont | hidden (under 11) | hidden (under 11) | 19 | no row |

## Limits

- CMS hides counts under 11. Hidden is not zero; totals are lower bounds.
- This data has no enrollment counts. Do not rank states per person.
