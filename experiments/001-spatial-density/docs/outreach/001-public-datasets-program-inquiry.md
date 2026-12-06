# Draft: inquiry to the Google Cloud Public Datasets Program

- **Status:** on hold. The owner decided on 2026-12-04 to wait until there are visualization demos of the data. Not sent.
- **To:** public-data-help@google.com (the onboarding contact on [Google Cloud datasets](https://cloud.google.com/datasets)); `bq-public-data@google.com` is the alternative listed on [BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data).
- **Request UUID:** `28a65f3b-9b12-4eb6-938e-7c12d6f82541`
- **Updated:** 2026-12-04 for the owner's decisions (bronze private, silver and gold public, CC BY 4.0). The owner is reviewing it to send.

---

**Subject:** Proposal: FCC Antenna Structure Registration data as a BigQuery public dataset

Hi Public Datasets team,

I'd like to propose the FCC Antenna Structure Registration (ASR) database for the Google Cloud Public Datasets Program. It covers roughly 200,000 registered antenna structures across the United States, with coordinates, heights, structure types, status and ownership. The FCC refreshes it weekly and publishes it as U.S. Government public domain data.

I maintain an open pipeline that loads every FCC record type and field into BigQuery, keeps each weekly snapshot, and tracks ownership and status changes over time, with a star schema ready for BigQuery GIS. It runs in my Google Cloud project, computational-experiments, in three layers. The raw layer keeps every field as delivered and stays private, because it includes individual owners' contact details. The typed and star schema layers leave those contact details out, and I plan to make them public under CC BY 4.0, crediting the FCC as the source. The code is at https://github.com/dhk/computational-experiments.

Would this be a fit for the program, and if so, what would you need from me to evaluate it?

Thanks,
Dave Holmes-Kinsella

---

## Notes for the owner (not part of the email)

- The registration count comes from a third-party count of the 22 Nov 2026 file (198,135 registrations), not from our own load yet; update it after the first run.
- Google's stated interest is in "high-value, high-demand" datasets and geospatial data for BigQuery GIS ([Google Cloud blog, Aug 2018](https://cloud.google.com/blog/products/data-analytics/expanding-our-public-datasets-geospatial-and-ml-based-analytics)). Demand is the weak point; a published article or usage numbers from the self-hosted copy would strengthen a follow-up.
- The email says the public layers are planned, because they go public only after the first real load checks out. If they are public by the time you send it, change "I plan to make them public" to "they are public" and add the dataset names `computational-experiments.fcc_wireless_silver` and `computational-experiments.fcc_wireless`.
