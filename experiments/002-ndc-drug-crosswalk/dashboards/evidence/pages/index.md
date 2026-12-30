---
title: NDC dashboard test cases
---

Six dashboards over the public [NDC drug crosswalk](https://huggingface.co/datasets/davehk/ndc-drug-crosswalk), each built to test one thing a dashboard tool has to get right. They come from section 9 of the dataset's [design note](https://github.com/dhk/computational-experiments/blob/main/experiments/002-ndc-drug-crosswalk/docs/design/001-ndc-public-dataset.md).

| Dashboard | What it tests |
|---|---|
| [Drill-down from a package](/drill-down) | Search on normalised NDC keys, many-to-many bridges, hierarchy navigation |
| [Price over time by class](/price-by-class) | As-of joins on a time series, and the December 2024 change in how NADAC averages generic prices |
| [Part B versus pharmacy price](/part-b-vs-nadac) | Carrying a unit conversion through a bridge table, and how a ratio misleads without it |
| [Market churn](/churn) | Change events and labeler renames |
| [Medicaid map](/medicaid-map) | Geography, and suppressed cells shown as suppressed, not zero |
| [Data quality](/data-quality) | A rejects view as a first-class page |

## The data

Built from the Hugging Face release `snapshot-2026-12-22`, pinned so a rebuild shows the same numbers. `ndcx dashboards-prep` turns the gold tables into the small files these pages read; the same tables are in BigQuery as `computational-experiments.ndc`.

Licence CC BY 4.0. The source data are U.S. Government works from FDA, NLM, CMS and the VA. An NDC listing does not mean FDA approval, presence in a CMS file does not mean coverage, and nothing here is for clinical or dosing decisions.
