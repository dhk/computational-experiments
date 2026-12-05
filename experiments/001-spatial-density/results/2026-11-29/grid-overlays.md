# Experiment 001: grid overlays and first comparison

Corpus: 157,605 structures, towers.json from fccasr render (5-decimal coordinates), snapshot 2026-11-29. Plane EPSG:5070 in international miles, origin EPSG:5070 natural origin (23N, 96W). Generated 2026-12-05T03:34:03Z.

Exclusions: duplicate_id 0, missing_coordinates 0, outside_conus_state 3,154, outside_envelope 0, input_rows 160,759.

Projection scale at the corpus points: meridional 0.9861 to 1.0098, parallel 0.9903 to 1.0141, areal 1.000000 to 1.000000.

## Layouts

| layout | nominal area mi² | memberships | occupied | max | p99 | full count s (median) |
|---|---:|---:|---:|---:|---:|---:|
| overlap_100mi | 10,000.0 | 4 | 1,459 | 2,659 | 1,991 | 0.011 |
| overlap_10mi | 100.0 | 4 | 80,344 | 258 | 60 | 0.021 |
| overlap_3mi | 9.0 | 4 | 290,516 | 124 | 12 | 0.063 |
| grid_100mi | 10,000.0 | 1 | 364 | 2,136 | 1,847 | 0.002 |
| grid_10mi | 100.0 | 1 | 20,016 | 243 | 60 | 0.005 |
| grid_3mi | 9.0 | 1 | 72,581 | 102 | 12 | 0.013 |
| h3_r2 | 33,514.4 | 1 | 118 | 4,775 | 4,401 | 0.073 |
| h3_r3 | 4,785.1 | 1 | 698 | 1,586 | 1,049 | 0.064 |
| h3_r4 | 683.5 | 1 | 4,077 | 518 | 279 | 0.067 |
| h3_r5 | 97.6 | 1 | 20,145 | 248 | 60 | 0.102 |
| h3_r6 | 13.9 | 1 | 61,547 | 122 | 16 | 0.134 |
| h3_r7 | 2.0 | 1 | 106,246 | 79 | 6 | 0.119 |
| h3_disk_r4 | 4,784.7 | 7 | 4,877 | 2,182 | 1,060 | 0.223 |
| h3_disk_r6 | 97.6 | 7 | 141,188 | 250 | 60 | 0.456 |
| h3_disk_r7 | 13.9 | 7 | 431,478 | 136 | 16 | 0.713 |

## Densest overlapping windows

**100 miles:** 2,659 at 33.983, -118.1339 (CA); 2,307 at 34.0842, -84.5517 (GA/AL); 2,250 at 42.3133, -88.1307 (IL/WI); 2,204 at 33.205, -96.8687 (TX/OK); 2,143 at 41.5964, -88.2112 (IL/IN)

**10 miles:** 258 at 28.012, -82.5025 (FL); 243 at 47.5307, -122.3482 (WA); 241 at 27.9399, -82.514 (FL); 240 at 47.5506, -122.2461 (WA); 230 at 34.0816, -117.621 (CA)

**3 miles:** 124 at 27.976, -82.5083 (FL); 102 at 47.5337, -122.2942 (WA); 93 at 47.5277, -122.3249 (WA); 89 at 27.9729, -82.4841 (FL); 88 at 47.5547, -122.303 (WA)

## Incremental updates

20,000 simulated ops (insert 5,909, relocate 8,050, delete 6,041). Three overlapping scales together: inserts 12–12 counter changes, deletes 12–12, relocations 0–24 (mean 16.1). Matches a full recount: True.

| layout | matches recount | insert µs p50 | relocate µs p50 | changes per insert | per relocation (max) |
|---|---|---:|---:|---:|---:|
| overlap_100mi | True | 4.7 | 8.1 | 4 | 8 |
| overlap_10mi | True | 5.4 | 9.8 | 4 | 8 |
| overlap_3mi | True | 5.5 | 10.7 | 4 | 8 |
| grid_100mi | True | 2.7 | 4.7 | 1 | 2 |
| grid_10mi | True | 2.9 | 5.1 | 1 | 2 |
| grid_3mi | True | 3.1 | 5.7 | 1 | 2 |
| h3_r2 | True | 3.0 | 5.1 | 1 | 2 |
| h3_r3 | True | 3.0 | 5.4 | 1 | 2 |
| h3_r4 | True | 3.2 | 5.7 | 1 | 2 |
| h3_r5 | True | 3.2 | 5.8 | 1 | 2 |
| h3_r6 | True | 3.4 | 6.4 | 1 | 2 |
| h3_r7 | True | 2.8 | 5.1 | 1 | 2 |
| h3_disk_r4 | True | 6.1 | 11.3 | 7 | 14 |
| h3_disk_r6 | True | 8.4 | 14.9 | 7 | 14 |
| h3_disk_r7 | True | 9.5 | 18.5 | 7 | 14 |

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
| kmeans_k100 | native | 0.909 | 0.80 | 0.687 | 0.93 | 0 |
| kmeans_k100 | rescored | 0.933 | 1.00 | 0.687 | 0.93 | 0 |
| minibatch_kmeans_k300 | native | 0.796 | 0.60 | 0.760 | 0.96 | 24 |
| minibatch_kmeans_k300 | rescored | 0.905 | 1.00 | 0.784 | 0.96 | 63 |
| kmeans_k300 | native | 0.822 | 0.60 | 0.780 | 0.97 | 22 |
| kmeans_k300 | rescored | 0.879 | 0.90 | 0.788 | 0.96 | 43 |
| minibatch_kmeans_k1000 | native | 0.679 | 0.50 | 0.719 | 0.96 | 104 |
| minibatch_kmeans_k1000 | rescored | 0.960 | 1.00 | 0.876 | 0.99 | 389 |
| kmeans_k1000 | native | 0.550 | 0.20 | 0.724 | 0.97 | 90 |
| kmeans_k1000 | rescored | 0.954 | 1.00 | 0.868 | 0.97 | 340 |
| minibatch_kmeans_k3000 | native | 0.483 | 0.20 | 0.652 | 0.86 | 73 |
| minibatch_kmeans_k3000 | rescored | 0.984 | 1.00 | 0.938 | 0.98 | 1,308 |
| kmeans_k3000 | native | 0.565 | 0.30 | 0.699 | 0.95 | 131 |
| kmeans_k3000 | rescored | 0.978 | 1.00 | 0.932 | 0.96 | 964 |
| minibatch_kmeans_k10000 | native | 0.233 | 0.00 | 0.501 | 0.62 | 47 |
| minibatch_kmeans_k10000 | rescored | 0.997 | 0.90 | 0.968 | 0.98 | 4,551 |

### 10 miles

| method | order | capture@10 | recall@10 | capture@100 | recall@100 | dupes walked@100 |
|---|---|---:|---:|---:|---:|---:|
| overlap_10mi | native | 0.898 | 0.90 | 0.851 | 0.93 | 231 |
| overlap_10mi | rescored | 0.898 | 0.90 | 0.851 | 0.93 | 231 |
| grid_10mi | native | 0.824 | 0.60 | 0.790 | 0.85 | 0 |
| grid_10mi | rescored | 0.824 | 0.60 | 0.790 | 0.85 | 0 |
| h3_r4 | native | 0.359 | 0.00 | 0.324 | 0.23 | 0 |
| h3_r4 | rescored | 0.474 | 0.00 | 0.386 | 0.23 | 0 |
| h3_r5 | native | 0.773 | 1.00 | 0.759 | 0.87 | 0 |
| h3_r5 | rescored | 0.787 | 0.90 | 0.767 | 0.89 | 0 |
| h3_disk_r6 | native | 0.937 | 1.00 | 0.902 | 0.95 | 275 |
| h3_disk_r6 | rescored | 0.939 | 1.00 | 0.923 | 0.96 | 255 |
| minibatch_kmeans_k100 | native | 0.164 | 0.00 | 0.108 | 0.06 | 0 |
| minibatch_kmeans_k100 | rescored | 0.331 | 0.10 | 0.108 | 0.06 | 0 |
| kmeans_k100 | native | 0.202 | 0.00 | 0.119 | 0.04 | 0 |
| kmeans_k100 | rescored | 0.339 | 0.00 | 0.119 | 0.04 | 0 |
| minibatch_kmeans_k300 | native | 0.352 | 0.20 | 0.285 | 0.18 | 0 |
| minibatch_kmeans_k300 | rescored | 0.566 | 0.30 | 0.347 | 0.19 | 0 |
| kmeans_k300 | native | 0.359 | 0.10 | 0.306 | 0.25 | 0 |
| kmeans_k300 | rescored | 0.554 | 0.20 | 0.363 | 0.26 | 0 |
| minibatch_kmeans_k1000 | native | 0.628 | 0.30 | 0.605 | 0.61 | 0 |
| minibatch_kmeans_k1000 | rescored | 0.847 | 0.70 | 0.671 | 0.64 | 0 |
| kmeans_k1000 | native | 0.715 | 0.50 | 0.656 | 0.74 | 0 |
| kmeans_k1000 | rescored | 0.855 | 0.90 | 0.707 | 0.76 | 0 |
| minibatch_kmeans_k3000 | native | 0.646 | 0.30 | 0.639 | 0.51 | 1 |
| minibatch_kmeans_k3000 | rescored | 0.873 | 0.90 | 0.843 | 0.87 | 29 |
| kmeans_k3000 | native | 0.838 | 0.60 | 0.817 | 0.85 | 0 |
| kmeans_k3000 | rescored | 0.931 | 0.90 | 0.860 | 0.91 | 0 |
| minibatch_kmeans_k10000 | native | 0.327 | 0.10 | 0.396 | 0.14 | 2 |
| minibatch_kmeans_k10000 | rescored | 0.961 | 1.00 | 0.909 | 0.97 | 417 |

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
| h3_disk_r7 | native | 0.909 | 0.70 | 0.847 | 0.80 | 157 |
| h3_disk_r7 | rescored | 0.880 | 0.90 | 0.896 | 0.93 | 155 |
| minibatch_kmeans_k100 | native | 0.043 | 0.00 | 0.024 | 0.00 | 0 |
| minibatch_kmeans_k100 | rescored | 0.080 | 0.00 | 0.024 | 0.00 | 0 |
| kmeans_k100 | native | 0.068 | 0.00 | 0.038 | 0.01 | 0 |
| kmeans_k100 | rescored | 0.102 | 0.00 | 0.038 | 0.01 | 0 |
| minibatch_kmeans_k300 | native | 0.070 | 0.00 | 0.099 | 0.04 | 0 |
| minibatch_kmeans_k300 | rescored | 0.238 | 0.00 | 0.133 | 0.04 | 0 |
| kmeans_k300 | native | 0.091 | 0.00 | 0.108 | 0.04 | 0 |
| kmeans_k300 | rescored | 0.239 | 0.00 | 0.132 | 0.04 | 0 |
| minibatch_kmeans_k1000 | native | 0.216 | 0.00 | 0.213 | 0.11 | 0 |
| minibatch_kmeans_k1000 | rescored | 0.395 | 0.10 | 0.308 | 0.16 | 0 |
| kmeans_k1000 | native | 0.295 | 0.30 | 0.256 | 0.10 | 0 |
| kmeans_k1000 | rescored | 0.404 | 0.30 | 0.330 | 0.12 | 0 |
| minibatch_kmeans_k3000 | native | 0.342 | 0.40 | 0.328 | 0.26 | 0 |
| minibatch_kmeans_k3000 | rescored | 0.610 | 0.70 | 0.598 | 0.49 | 0 |
| kmeans_k3000 | native | 0.433 | 0.40 | 0.422 | 0.35 | 0 |
| kmeans_k3000 | rescored | 0.625 | 0.70 | 0.568 | 0.45 | 0 |
| minibatch_kmeans_k10000 | native | 0.272 | 0.20 | 0.390 | 0.23 | 0 |
| minibatch_kmeans_k10000 | rescored | 0.821 | 0.80 | 0.831 | 0.88 | 46 |

Total run time 115 s. Versions: python 3.13.18, numpy 2.5.5, scipy 1.18.1, scikit-learn 1.9.1, h3 4.5.1, pyproj 3.8.0, duckdb 1.5.6.
