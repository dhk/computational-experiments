"""K-means comparators: full K-means and MiniBatch K-means on the projected plane.

Clusters are centroids with members, not count-ranked windows, so they are
reported two ways: natively (cluster sizes and spread) and on the common
fixed-area objective in ``evaluate``, where each centroid is scored by how many
points fall in a square of the window width centred on it.
"""

from __future__ import annotations

import time

import numpy as np

K_SWEEP = (100, 300, 1000, 3000, 10000)  # k=30,000 MiniBatch ran past 6 minutes on the dev container
BATCH_SIZE = 4096


def fit(x: np.ndarray, y: np.ndarray, k: int, minibatch: bool, seed: int = 1) -> dict:
    from sklearn.cluster import KMeans, MiniBatchKMeans
    pts = np.column_stack([x, y])
    if minibatch:
        model = MiniBatchKMeans(n_clusters=k, batch_size=BATCH_SIZE, n_init=3, random_state=seed)
    else:
        model = KMeans(n_clusters=k, n_init=1, random_state=seed)
    t0 = time.perf_counter()
    labels = model.fit_predict(pts)
    secs = time.perf_counter() - t0
    sizes = np.bincount(labels, minlength=k)
    # root-mean-square distance of members from their centroid, a native measure of spread
    d2 = ((pts - model.cluster_centers_[labels]) ** 2).sum(axis=1)
    rms = np.sqrt(np.bincount(labels, weights=d2, minlength=k) / np.maximum(sizes, 1))
    return {"method": "minibatch_kmeans" if minibatch else "kmeans", "k": k, "seed": seed,
            "fit_seconds": secs, "iterations": int(model.n_iter_), "inertia": float(model.inertia_),
            "centers": model.cluster_centers_, "sizes": sizes, "rms_mi": rms}
