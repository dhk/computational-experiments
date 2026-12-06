---
license: cc-by-4.0
pretty_name: "FCC Public Data: towers and microwave links"
language:
- en
tags:
- fcc
- telecommunications
- antenna-structure-registration
- universal-licensing-system
- geospatial
- public-records
size_categories:
- {{size_category}}
configs:
{{configs}}
---

# FCC Public Data: towers and microwave links

A star schema of every registered antenna structure in the United States, its owner and status history, and the licensed antennas and microwave paths on those structures. It is built from two public FCC sources, typed and joined, with history kept as slowly changing dimensions.

- **ASR snapshot:** {{asr_snapshot}}
- **ULS snapshot:** {{uls_snapshot}}
- **Map:** [fcc-wireless.dhk.io](https://fcc-wireless.dhk.io/)
- **BigQuery:** `computational-experiments.fcc_wireless`
- **Code and full pipeline:** [github.com/dhk/computational-experiments](https://github.com/dhk/computational-experiments/tree/main/experiments/001-spatial-density), Experiment 001

## Sources

- **Antenna Structure Registration (ASR):** the FCC's register of structures that need FAA notice, from the weekly complete public access files (`https://data.fcc.gov/download/pub/uls/complete/`). Field meanings follow the FCC's [ASR data element definitions](https://www.fcc.gov/sites/default/files/patower-4.pdf).
- **Universal Licensing System (ULS):** the FCC's licence records for microwave, cellular site-based, private and commercial land mobile, and paging services, from the ULS complete public access files in the same folder.

Both are U.S. Government works in the public domain. This dataset's licence covers the derived tables (their structure, typing and history), not the underlying facts.

## Tables

| Table | Source | Rows | Size |
|---|---|---|---|
{{tables}}

Every column is described in the data dictionaries: [ASR](https://github.com/dhk/computational-experiments/blob/main/experiments/001-spatial-density/docs/data-dictionary.md) and [ULS](https://github.com/dhk/computational-experiments/blob/main/experiments/001-spatial-density/docs/uls-data-dictionary.md). The same tables are in BigQuery as `computational-experiments.fcc_wireless`.

## Owner and licensee names

Names are withheld where the filer may be a person:

- **ASR owners:** `dim_owner.entity_name` is null where the owner's entity type is Individual or not given.
- **ULS licensees:** `uls_dim_licence.licensee_name` is null where the applicant type is Individual or not given.

This is a public interest dataset, and publishing people's names in bulk without a real assessment does not serve that interest. Anyone who needs the name can follow the record link to the FCC's own public record: `dim_structure.asr_record_url` for a structure and `uls_dim_licence.uls_record_url` for a licence.

Contact details (addresses, phone numbers, email addresses, personal name parts) are not in this dataset at all.

## Antenna azimuth

`uls_fact_antenna_snapshot.azimuth` is exactly what the licensee filed. The FCC uses two codes in that field: FCC Form 601 Schedule I (Supplementary Schedule 2, item 15) says "For omnidirectional antennas, enter '360'" and, for a directional antenna without a fixed azimuth, "enter 999". Two derived columns sit beside it:

| `azimuth_code` | Filed `azimuth` | `azimuth_deg` |
|---|---|---|
| `directional` | 0 to under 360 | the same value |
| `directional` | 360, with a beamwidth above 0 and below 360 | 0 (due north) |
| `omnidirectional` | 360, with a beamwidth of 360, none, or outside that range | null |
| `no_fixed_azimuth` | 999 | null |
| `invalid` | any other value | null |
| `missing` | none | null |

Use `azimuth_deg` for direction and `azimuth_code` to filter. The map and the BigQuery wedge view draw only `directional` antennas. `uls_fact_microwave_path.bearing_deg` is computed from the two endpoints, rounded to 0.1 degree, and runs from 0 to under 360.

## Known gaps

- About half of ASR owner rows have no entity type, so their names are withheld. Whether many of them are businesses filed without a type is being checked in [issue 45](https://github.com/dhk/computational-experiments/issues/45).
- Antenna beams are nominal: azimuth and beamwidth as filed, decoded as above, not measured coverage.
- Coordinates are as filed, NAD83. Some licence locations cite no registered structure, and `uls_bridge_structure_location.match_quality` says how each one was matched.
- These are the analysis tables (the "gold" layer in BigQuery). The typed source records and full histories may follow; the raw FCC files and the private bronze layer, which hold contact details, are not published.

## Use

```python
from datasets import load_dataset
structures = load_dataset("{{repo}}", "dim_structure", split="train")
```

Or query the Parquet files directly, for example with DuckDB:

```sql
select structure_state_code, count(*) from 'data/asr/dim_structure.parquet' group by 1 order by 2 desc;
```

## Licence and credit

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit: Dave Holmes-Kinsella (github.com/dhk/computational-experiments), from the Federal Communications Commission Antenna Structure Registration and Universal Licensing System public access files.
