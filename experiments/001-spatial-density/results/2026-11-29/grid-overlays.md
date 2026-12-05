# Experiment 001: grid overlays and first comparison

Corpus: 157,605 structures, ASR gold Parquet, snapshot 2026-11-29. Plane EPSG:5070 in international miles, origin EPSG:5070 natural origin (23N, 96W). Generated 2026-12-05T08:25:50Z.

Exclusions: duplicate_id 0, missing_coordinates 0, outside_conus_state 3,154, outside_envelope 0, input_rows 160,759.

Projection scale at the corpus points: meridional 0.9861 to 1.0098, parallel 0.9903 to 1.0141, areal 1.000000 to 1.000000.

## Layouts

| layout | nominal area mi² | memberships | occupied | max | p99 | full count s (median) |
|---|---:|---:|---:|---:|---:|---:|
| overlap_100mi | 10,000.0 | 4 | 1,459 | 2,660 | 1,991 | 0.036 |
| overlap_10mi | 100.0 | 4 | 80,344 | 258 | 60 | 0.060 |
| overlap_3mi | 9.0 | 4 | 290,522 | 124 | 12 | 0.124 |
| grid_100mi | 10,000.0 | 1 | 364 | 2,136 | 1,847 | 0.009 |
| grid_10mi | 100.0 | 1 | 20,016 | 243 | 60 | 0.014 |
| grid_3mi | 9.0 | 1 | 72,583 | 102 | 12 | 0.026 |
| h3_r2 | 33,514.4 | 1 | 118 | 4,775 | 4,401 | 0.119 |
| h3_r3 | 4,785.1 | 1 | 698 | 1,586 | 1,049 | 0.131 |
| h3_r4 | 683.5 | 1 | 4,077 | 518 | 279 | 0.137 |
| h3_r5 | 97.6 | 1 | 20,145 | 248 | 60 | 0.148 |
| h3_r6 | 13.9 | 1 | 61,546 | 122 | 16 | 0.165 |
| h3_r7 | 2.0 | 1 | 106,240 | 79 | 6 | 0.183 |
| h3_disk_r4 | 4,784.7 | 7 | 4,877 | 2,182 | 1,060 | 0.310 |
| h3_disk_r6 | 97.6 | 7 | 141,187 | 250 | 60 | 0.854 |
| h3_disk_r7 | 13.9 | 7 | 431,482 | 136 | 16 | 1.309 |

## Densest overlapping windows

**100 miles:** 2,660 at 33.983, -118.1339 (CA); 2,307 at 34.0842, -84.5517 (GA/AL); 2,250 at 42.3133, -88.1307 (IL/WI); 2,204 at 33.205, -96.8687 (TX/OK); 2,143 at 41.5964, -88.2112 (IL/IN)

**10 miles:** 258 at 28.012, -82.5025 (FL); 243 at 47.5307, -122.3482 (WA); 241 at 27.9399, -82.514 (FL); 240 at 47.5506, -122.2461 (WA); 230 at 34.0816, -117.621 (CA)

**3 miles:** 124 at 27.976, -82.5083 (FL); 102 at 47.5337, -122.2942 (WA); 93 at 47.5277, -122.3249 (WA); 89 at 27.9729, -82.4841 (FL); 88 at 47.5547, -122.303 (WA)

## Incremental updates

20,000 simulated ops (insert 5,909, relocate 8,050, delete 6,041). Three overlapping scales together: inserts 12–12 counter changes, deletes 12–12, relocations 0–24 (mean 16.1). Matches a full recount: True.

| layout | matches recount | insert µs p50 | relocate µs p50 | changes per insert | per relocation (max) |
|---|---|---:|---:|---:|---:|
| overlap_100mi | True | 6.6 | 11.9 | 4 | 8 |
| overlap_10mi | True | 7.0 | 13.0 | 4 | 8 |
| overlap_3mi | True | 7.3 | 14.3 | 4 | 8 |
| grid_100mi | True | 4.3 | 7.5 | 1 | 2 |
| grid_10mi | True | 4.4 | 7.8 | 1 | 2 |
| grid_3mi | True | 4.7 | 8.6 | 1 | 2 |
| h3_r2 | True | 4.7 | 7.9 | 1 | 2 |
| h3_r3 | True | 4.8 | 8.2 | 1 | 2 |
| h3_r4 | True | 4.8 | 8.3 | 1 | 2 |
| h3_r5 | True | 5.0 | 8.6 | 1 | 2 |
| h3_r6 | True | 5.1 | 9.1 | 1 | 2 |
| h3_r7 | True | 5.1 | 9.3 | 1 | 2 |
| h3_disk_r4 | True | 16.6 | 31.4 | 7 | 14 |
| h3_disk_r6 | True | 17.9 | 33.3 | 7 | 14 |
| h3_disk_r7 | True | 19.0 | 36.0 | 7 | 14 |

## Common fixed-area objective

Each method's candidates scored by points in a square of the scale's width centred on each; duplicates (≥25% shared area) skipped. Capture = sum of the top-N distinct squares over the scan reference's; recall = share of the reference's top-N matched.

### 100 miles

| method | order | capture@10 | recall@10 | capture@100 | recall@100 | dupes walked@100 |
|---|---|---:|---:|---:|---:|---:|
| overlap_100mi | native | 0.916 | 1.00 | 0.756 | 0.97 | 371 |
| overlap_100mi | rescored | 0.916 | 1.00 | 0.756 | 0.97 | 371 |
| grid_100mi | native | 0.781 | 0.80 | 0.758 | 0.98 | 0 |
| grid_100mi | rescored | 0.781 | 0.80 | 0.758 | 0.98 | 0 |
| h3_r2 | native | 0.586 | 0.40 | 0.362 | 0.51 | 0 |
| h3_r2 | rescored | 0.667 | 0.40 | 0.363 | 0.51 | 0 |
| h3_r3 | native | 0.868 | 0.80 | 0.886 | 0.95 | 9 |
| h3_r3 | rescored | 0.884 | 0.60 | 0.914 | 0.93 | 27 |
| h3_disk_r4 | native | 0.916 | 0.90 | 0.838 | 0.96 | 740 |
| h3_disk_r4 | rescored | 0.970 | 1.00 | 0.952 | 1.00 | 743 |
| minibatch_kmeans_k100 | native | 0.835 | 0.80 | 0.666 | 0.88 | 0 |
| minibatch_kmeans_k100 | rescored | 0.888 | 0.80 | 0.666 | 0.88 | 0 |
| kmeans_k100 | native | 0.909 | 0.80 | 0.686 | 0.93 | 0 |
| kmeans_k100 | rescored | 0.933 | 1.00 | 0.686 | 0.93 | 0 |
| minibatch_kmeans_k300 | native | 0.796 | 0.60 | 0.760 | 0.96 | 24 |
| minibatch_kmeans_k300 | rescored | 0.905 | 1.00 | 0.784 | 0.96 | 63 |
| kmeans_k300 | native | 0.822 | 0.60 | 0.780 | 0.97 | 22 |
| kmeans_k300 | rescored | 0.879 | 0.90 | 0.788 | 0.96 | 43 |
| minibatch_kmeans_k1000 | native | 0.659 | 0.40 | 0.715 | 0.95 | 105 |
| minibatch_kmeans_k1000 | rescored | 0.970 | 0.90 | 0.884 | 0.97 | 372 |
| kmeans_k1000 | native | 0.571 | 0.30 | 0.723 | 0.97 | 88 |
| kmeans_k1000 | rescored | 0.946 | 0.90 | 0.871 | 0.99 | 312 |
| minibatch_kmeans_k3000 | native | 0.533 | 0.40 | 0.638 | 0.84 | 66 |
| minibatch_kmeans_k3000 | rescored | 0.985 | 1.00 | 0.936 | 0.98 | 1,369 |
| kmeans_k3000 | native | 0.667 | 0.40 | 0.692 | 0.92 | 148 |
| kmeans_k3000 | rescored | 0.975 | 1.00 | 0.931 | 0.99 | 996 |
| minibatch_kmeans_k10000 | native | 0.271 | 0.00 | 0.513 | 0.67 | 32 |
| minibatch_kmeans_k10000 | rescored | 0.997 | 0.90 | 0.966 | 0.97 | 4,431 |

### 10 miles

| method | order | capture@10 | recall@10 | capture@100 | recall@100 | dupes walked@100 |
|---|---|---:|---:|---:|---:|---:|
| overlap_10mi | native | 0.898 | 0.90 | 0.851 | 0.93 | 231 |
| overlap_10mi | rescored | 0.898 | 0.90 | 0.851 | 0.93 | 231 |
| grid_10mi | native | 0.824 | 0.60 | 0.790 | 0.85 | 0 |
| grid_10mi | rescored | 0.824 | 0.60 | 0.790 | 0.85 | 0 |
| h3_r4 | native | 0.359 | 0.00 | 0.324 | 0.23 | 0 |
| h3_r4 | rescored | 0.474 | 0.00 | 0.386 | 0.23 | 0 |
| h3_r5 | native | 0.773 | 1.00 | 0.759 | 0.86 | 0 |
| h3_r5 | rescored | 0.787 | 0.90 | 0.767 | 0.88 | 0 |
| h3_disk_r6 | native | 0.937 | 1.00 | 0.902 | 0.95 | 275 |
| h3_disk_r6 | rescored | 0.939 | 1.00 | 0.922 | 0.96 | 255 |
| minibatch_kmeans_k100 | native | 0.164 | 0.00 | 0.108 | 0.06 | 0 |
| minibatch_kmeans_k100 | rescored | 0.331 | 0.10 | 0.108 | 0.06 | 0 |
| kmeans_k100 | native | 0.202 | 0.00 | 0.119 | 0.04 | 0 |
| kmeans_k100 | rescored | 0.339 | 0.00 | 0.119 | 0.04 | 0 |
| minibatch_kmeans_k300 | native | 0.352 | 0.20 | 0.285 | 0.19 | 0 |
| minibatch_kmeans_k300 | rescored | 0.566 | 0.30 | 0.347 | 0.20 | 0 |
| kmeans_k300 | native | 0.359 | 0.10 | 0.306 | 0.26 | 0 |
| kmeans_k300 | rescored | 0.554 | 0.20 | 0.363 | 0.27 | 0 |
| minibatch_kmeans_k1000 | native | 0.701 | 0.50 | 0.607 | 0.58 | 0 |
| minibatch_kmeans_k1000 | rescored | 0.830 | 0.80 | 0.688 | 0.62 | 0 |
| kmeans_k1000 | native | 0.703 | 0.40 | 0.612 | 0.67 | 0 |
| kmeans_k1000 | rescored | 0.803 | 0.60 | 0.679 | 0.70 | 0 |
| minibatch_kmeans_k3000 | native | 0.579 | 0.40 | 0.628 | 0.50 | 1 |
| minibatch_kmeans_k3000 | rescored | 0.875 | 0.90 | 0.847 | 0.86 | 28 |
| kmeans_k3000 | native | 0.828 | 0.70 | 0.789 | 0.81 | 0 |
| kmeans_k3000 | rescored | 0.897 | 1.00 | 0.845 | 0.93 | 0 |
| minibatch_kmeans_k10000 | native | 0.327 | 0.10 | 0.352 | 0.07 | 1 |
| minibatch_kmeans_k10000 | rescored | 0.967 | 0.90 | 0.916 | 0.95 | 379 |

### 3 miles

| method | order | capture@10 | recall@10 | capture@100 | recall@100 | dupes walked@100 |
|---|---|---:|---:|---:|---:|---:|
| overlap_3mi | native | 0.863 | 1.00 | 0.845 | 0.85 | 196 |
| overlap_3mi | rescored | 0.863 | 1.00 | 0.845 | 0.85 | 196 |
| grid_3mi | native | 0.747 | 0.70 | 0.771 | 0.80 | 0 |
| grid_3mi | rescored | 0.747 | 0.70 | 0.771 | 0.80 | 0 |
| h3_r6 | native | 0.672 | 0.70 | 0.646 | 0.70 | 0 |
| h3_r6 | rescored | 0.678 | 0.70 | 0.676 | 0.62 | 0 |
| h3_r7 | native | 0.719 | 0.90 | 0.706 | 0.68 | 14 |
| h3_r7 | rescored | 0.880 | 0.90 | 0.896 | 0.93 | 154 |
| h3_disk_r7 | native | 0.909 | 0.70 | 0.848 | 0.80 | 157 |
| h3_disk_r7 | rescored | 0.880 | 0.90 | 0.896 | 0.93 | 155 |
| minibatch_kmeans_k100 | native | 0.043 | 0.00 | 0.024 | 0.00 | 0 |
| minibatch_kmeans_k100 | rescored | 0.080 | 0.00 | 0.024 | 0.00 | 0 |
| kmeans_k100 | native | 0.066 | 0.00 | 0.037 | 0.01 | 0 |
| kmeans_k100 | rescored | 0.101 | 0.00 | 0.037 | 0.01 | 0 |
| minibatch_kmeans_k300 | native | 0.070 | 0.00 | 0.099 | 0.04 | 0 |
| minibatch_kmeans_k300 | rescored | 0.236 | 0.00 | 0.133 | 0.04 | 0 |
| kmeans_k300 | native | 0.091 | 0.00 | 0.108 | 0.04 | 0 |
| kmeans_k300 | rescored | 0.239 | 0.00 | 0.133 | 0.04 | 0 |
| minibatch_kmeans_k1000 | native | 0.193 | 0.00 | 0.216 | 0.12 | 0 |
| minibatch_kmeans_k1000 | rescored | 0.396 | 0.30 | 0.312 | 0.13 | 0 |
| kmeans_k1000 | native | 0.298 | 0.30 | 0.229 | 0.12 | 0 |
| kmeans_k1000 | rescored | 0.438 | 0.30 | 0.323 | 0.13 | 0 |
| minibatch_kmeans_k3000 | native | 0.423 | 0.40 | 0.343 | 0.24 | 0 |
| minibatch_kmeans_k3000 | rescored | 0.752 | 0.70 | 0.603 | 0.53 | 0 |
| kmeans_k3000 | native | 0.447 | 0.30 | 0.408 | 0.33 | 0 |
| kmeans_k3000 | rescored | 0.636 | 0.70 | 0.566 | 0.46 | 0 |
| minibatch_kmeans_k10000 | native | 0.271 | 0.20 | 0.295 | 0.12 | 0 |
| minibatch_kmeans_k10000 | rescored | 0.808 | 0.80 | 0.832 | 0.82 | 44 |

Total run time 322 s. Versions: python 3.12.13, numpy 2.5.5, scipy 1.18.1, scikit-learn 1.9.1, h3 4.5.1, pyproj 3.8.0, duckdb 1.5.6.
