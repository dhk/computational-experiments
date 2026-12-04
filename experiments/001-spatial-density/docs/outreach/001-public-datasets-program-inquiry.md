# Draft: inquiry to the Google Cloud Public Datasets Program

- **Status:** draft for the owner to review and send. Not sent.
- **To:** public-data-help@google.com (the onboarding contact on [Google Cloud datasets](https://cloud.google.com/datasets)); `bq-public-data@google.com` is the alternative listed on [BigQuery public datasets](https://docs.cloud.google.com/bigquery/public-data).
- **Request UUID:** `28a65f3b-9b12-4eb6-938e-7c12d6f82541`
- **Before sending:** replace the two bracketed placeholders once the self-hosted dataset is public, or remove that sentence if sending earlier.

---

**Subject:** Proposal: FCC Antenna Structure Registration data as a BigQuery public dataset

Hi Public Datasets team,

I'd like to propose the FCC Antenna Structure Registration (ASR) database for the Google Cloud Public Datasets Program. It covers roughly 200,000 registered antenna structures across the United States with coordinates, heights, structure types, status and ownership, is refreshed weekly by the FCC, and is published as U.S. Government public domain data.

I maintain an open pipeline that loads every FCC record type into BigQuery, keeps the weekly snapshots, and tracks ownership and status changes over time, with a star schema ready for BigQuery GIS. The code is MIT licensed at https://github.com/dhk/computational-experiments, and a self-hosted copy is at [project.dataset] with documentation at [link].

Would this be a fit for the program, and if so, what would you need from me to evaluate it?

Thanks,
Dave

---

## Notes for the owner (not part of the email)

- The registration count comes from a third-party count of the 22 Nov 2026 file (198,135 registrations), not from our own load yet; update it after the first run.
- Google's stated interest is in "high-value, high-demand" datasets and geospatial data for BigQuery GIS ([Google Cloud blog, Aug 2018](https://cloud.google.com/blog/products/data-analytics/expanding-our-public-datasets-geospatial-and-ml-based-analytics)). Demand is the weak point; a published article or usage numbers from the self-hosted copy would strengthen a follow-up.
- The email says "every FCC record type", which includes individuals' contact details. Google may ask about that; section 6 of the design note has the answer.
