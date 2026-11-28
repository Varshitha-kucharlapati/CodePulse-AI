from bisect import bisect_right
from math import log

FEATURE_BINS = {
    "prior_builds_30d": (2, 5, 10, 25, 50, 100),
    "prior_build_failure_rate_30d": (0.01, 0.1, 0.25, 0.5, 0.75, 1),
}
SCORE_BINS = tuple(index / 10 for index in range(1, 10))


def histogram(values, edges):
    # The last bucket is reserved for missing inputs.
    counts = [0] * (len(edges) + 2)
    for value in values:
        counts[-1 if value is None else bisect_right(edges, value)] += 1
    return counts


def reference(rows, schema_version):
    return {
        "schema_version": schema_version,
        "features": {
            feature: {
                "edges": list(edges),
                "counts": histogram((row["features"][feature] for row in rows), edges),
            }
            for feature, edges in FEATURE_BINS.items()
        },
    }


def stability_index(observed, expected):
    # Add half a count to each bucket so an empty bucket has finite mass.
    size = len(observed)
    left, right = sum(observed) + size / 2, sum(expected) + size / 2
    return sum(
        (p - q) * log(p / q)
        for current, baseline in zip(observed, expected, strict=True)
        for p, q in [((current + 0.5) / left, (baseline + 0.5) / right)]
    )
