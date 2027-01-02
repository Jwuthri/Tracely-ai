"""Embedding clustering: pick UMAP-then-HDBSCAN vs direct cosine HDBSCAN by `n`.

For small/moderate sets we cluster directly on cosine distance — robust to duplicates and few
points. For large, diverse sets we UMAP-denoise first (HDBSCAN degrades in raw high-dim space).
UMAP is deliberately NOT used on small n: it is a manifold learner that, given few or
near-identical vectors, scatters them and HDBSCAN then finds phantom clusters.
"""

from __future__ import annotations

from tracely.config import settings

# What "clearly different" means for `ClusterEngine.split`, in mean cosine distance: two groups are
# apart when the distance between them is at least MIN_GAP and at least GAP_RATIO times the spread
# inside the looser one. HDBSCAN alone is not enough, since it finds groups in any cloud of points.
# ponytail: chosen on synthetic vectors, not measured on real embeddings. If one subject comes
# out as several issues raise them; if unrelated subjects stay together lower them.
MIN_GAP = 0.3
GAP_RATIO = 1.5


def _unit(matrix):
    import numpy as np

    x = np.atleast_2d(np.asarray(matrix, dtype="float64"))
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)


def profile(matrix) -> tuple:
    """(mean unit vector, spread) of a group: all `distance` and `apart` need. The spread is the
    mean cosine distance between two different rows, 0 for a single one."""
    x = _unit(matrix)
    n, mean = len(x), x.mean(axis=0)
    return mean, 1 - (n * (mean @ mean) - 1) / (n - 1) if n > 1 else 0.0


def distance(a: tuple, b: tuple) -> float:
    """Mean cosine distance between the rows of two profiled groups."""
    return float(1 - a[0] @ b[0])


def apart(a: tuple, b: tuple) -> bool:
    """Whether two profiled groups are clearly different subjects."""
    return distance(a, b) >= max(MIN_GAP, GAP_RATIO * max(a[1], b[1]))


class ClusterEngine:
    """Pure-ish encapsulation of the cluster regime selection. The heavy libs (numpy, hdbscan,
    umap, sklearn) are lazy-imported so workers/API start without them.

    `min_cluster_size` and `umap_min_n` default to the project settings but can be overridden in
    tests.
    """

    def __init__(
        self,
        min_cluster_size: int | None = None,
        umap_min_n: int | None = None,
    ) -> None:
        self.min_cluster_size = (
            min_cluster_size if min_cluster_size is not None else settings.fi_min_cluster_size
        )
        self.umap_min_n = umap_min_n if umap_min_n is not None else settings.fi_umap_min_n

    def split(self, matrix) -> list[list[int]]:
        """Partition the rows into clearly different groups, largest first. One group means "leave
        it whole". Splitting any returned group again yields that same group: callers re-run this on
        the groups they kept, and a second pass must find nothing new."""
        x = _unit(matrix)
        todo, done = [list(range(len(x)))], []
        while todo:
            rows = todo.pop()
            parts = self._partition(x[rows])
            if len(parts) == 1:
                done.append(rows)
            else:
                todo += [[rows[i] for i in part] for part in parts]
        return sorted(done, key=lambda g: (-len(g), g[0]))

    def _partition(self, x) -> list[list[int]]:
        import numpy as np

        labels = np.asarray(self.labels_for(x))
        groups = [np.flatnonzero(labels == lab).tolist() for lab in sorted(set(labels) - {-1})]
        if len(groups) < 2:
            return [list(range(len(x)))]
        # Join the closest pair that is not clearly apart until every pair is.
        profiles = [profile(x[g]) for g in groups]
        mean = np.stack([m for m, _ in profiles])
        spread = np.array([r for _, r in profiles])
        gap = 1 - mean @ mean.T
        np.fill_diagonal(gap, np.inf)
        while True:
            joinable = gap < np.maximum(MIN_GAP, GAP_RATIO * np.maximum.outer(spread, spread))
            if not joinable.any():
                break
            i, j = np.unravel_index(np.argmin(np.where(joinable, gap, np.inf)), gap.shape)
            groups[i] += groups[j]
            groups[j] = []
            mean[i], spread[i] = profile(x[groups[i]])
            gap[i] = gap[:, i] = 1 - mean @ mean[i]
            gone = [k for k, g in enumerate(groups) if not g or k == i]
            gap[i, gone] = gap[gone, i] = gap[j] = gap[:, j] = np.inf
        groups = sorted((sorted(g) for g in groups if g), key=lambda g: (-len(g), g[0]))
        if len(groups) == 1:
            return [list(range(len(x)))]
        # An outlier joins the group it resembles, else it stays with the largest.
        profiles = [profile(x[g]) for g in groups]
        for row in np.flatnonzero(labels == -1).tolist():
            p = profile(x[row])
            best = min(range(len(groups)), key=lambda k: distance(p, profiles[k]))
            groups[0 if apart(p, profiles[best]) else best].append(row)
        return [sorted(g) for g in groups]

    def labels_for(self, matrix) -> list[int]:
        """Return one cluster label per row. Label `-1` is HDBSCAN noise (caller should drop)."""
        import numpy as np

        X = np.asarray(matrix, dtype="float64")
        n = len(X)
        if n < 4:
            return [-1] * n  # defer to structural evidence on small samples

        import hdbscan

        if n < self.umap_min_n:
            from sklearn.metrics.pairwise import cosine_distances

            d = cosine_distances(X).astype("float64")
            labels = hdbscan.HDBSCAN(
                min_cluster_size=self.min_cluster_size,
                min_samples=1,
                metric="precomputed",
            ).fit_predict(d)
            return [int(x) for x in labels]

        import umap

        reducer = umap.UMAP(
            n_neighbors=min(15, n - 1),
            n_components=min(5, n - 1),
            metric="cosine",
            random_state=42,
        )
        reduced = reducer.fit_transform(X.astype("float32"))
        labels = hdbscan.HDBSCAN(min_cluster_size=self.min_cluster_size, min_samples=1).fit_predict(
            reduced
        )
        return [int(x) for x in labels]
