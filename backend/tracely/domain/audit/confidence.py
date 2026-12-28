"""Pair whole instructions, keeping repeated trials and probe/control pairs together."""

from collections import defaultdict


def paired_evidence(groups, outcomes):
    left, right = groups
    # Either a reused instruction or a declared probe/control link induces dependence.
    # Union the connected components so neither can inflate the sample size.
    parent = list(range(len(left)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    links = {}
    repeats = defaultdict(list)
    for i, row in enumerate(left):
        keys = [("instruction", outcomes[0][i][0])]
        if pair := row.seed.get("pair_id"):
            keys.append(("pair", pair))
        for key in keys:
            parent[root(i)] = root(links.setdefault(key, i))
        if row.seed_id:
            repeats[row.seed_id].append(i)

    clusters = defaultdict(int)
    membership = defaultdict(list)
    for i, ((_, before), (_, after)) in enumerate(zip(*outcomes, strict=True)):
        clusters[root(i)] += int(after) - int(before)
        membership[root(i)].append(i)

    unstable = []
    repeated = 0
    for indices in repeats.values():
        if len(indices) < 2:
            continue
        repeated += 1
        counts = [sum(side[i][1] for i in indices) for side in outcomes]
        if any(0 < count < len(indices) for count in counts):
            unstable.append(
                dict(
                    trial=indices[0] + 1,
                    total=len(indices),
                    baseline=counts[0],
                    candidate=counts[1],
                    left=left[indices[0]].id,
                    right=right[indices[0]].id,
                )
            )

    evidence = dict(
        lower=sum(d < 0 for d in clusters.values()),
        higher=sum(d > 0 for d in clusters.values()),
        tied=sum(d == 0 for d in clusters.values()),
        repeated=repeated,
        unstable=unstable,
    )

    # Split only on labels saved before execution. A reused instruction or linked
    # control crossing the partition disqualifies the whole group on both sides.
    buckets = {"holdout": [], "other": [], "overlap": []}
    for indices in membership.values():
        held = ["holdout" in (left[i].seed.get("tags") or []) for i in indices]
        bucket = "holdout" if all(held) else "overlap" if any(held) else "other"
        buckets[bucket].append(indices)

    def cohort(parts):
        delta = [clusters[root(indices[0])] for indices in parts]
        return dict(
            lower=sum(d < 0 for d in delta),
            higher=sum(d > 0 for d in delta),
            tied=sum(d == 0 for d in delta),
            trials=sum(map(len, parts)),
            baseline=sum(outcomes[0][i][1] for group in parts for i in group),
            candidate=sum(outcomes[1][i][1] for group in parts for i in group),
        )

    return evidence, dict(
        holdout=cohort(buckets["holdout"]),
        other=cohort(buckets["other"]),
        overlap=len(buckets["overlap"]),
    )
