from collections import Counter
from math import isfinite
from statistics import fmean, median, pstdev

from backend.features.schema import CATEGORY_LIMIT, SCHEMA, VERSION, validate_row

ARTIFACT_VERSION = 1


def label(name, value):
    # Prefixes keep real categories distinct from missing and unseen buckets.
    return f"{name}=value:{value}"


def output_names(level, categories):
    names = []
    for name, kind in SCHEMA[level].items():
        if kind == "category":
            names.extend(label(name, value) for value in categories[name])
            names.extend([f"{name}=missing", f"{name}=unseen"])
        else:
            names.extend([name, f"{name}__missing"])
    return names


def fit_preprocessor(rows, assignments, *, level="commit", scale=True):
    """Fit exclusively on observations explicitly assigned to the training fold."""
    if level not in SCHEMA or type(scale) is not bool:
        raise ValueError("Invalid preprocessing configuration")
    if any(
        fold not in {"train", "validation", "test", "excluded"} for fold in assignments.values()
    ):
        raise ValueError("Invalid split assignment")
    training_ids = {identity for identity, fold in assignments.items() if fold == "train"}
    selected = {}
    for row in rows:
        identity = row.get("id")
        if identity not in training_ids:
            continue
        if identity in selected or validate_row(row)["level"] != level:
            raise ValueError("Duplicate or incompatible training row")
        selected[identity] = row
    if not selected or selected.keys() != training_ids:
        raise ValueError("Training split has missing rows or is empty")
    training = [selected[identity] for identity in sorted(selected)]
    numeric, categories = {}, {}
    for name, kind in SCHEMA[level].items():
        values = [row["features"][name] for row in training]
        present = [value for value in values if value is not None]
        if kind == "category":
            frequency = Counter(present)
            categories[name] = sorted(frequency, key=lambda value: (-frequency[value], value))[
                :CATEGORY_LIMIT
            ]
            continue
        fill = median(present) if present else 0
        filled = [fill if value is None else value for value in values]
        numeric[name] = {
            "fill": fill,
            "center": fmean(filled) if scale else 0,
            "scale": (pstdev(filled) or 1) if scale else 1,
        }
    return {
        "artifact_version": ARTIFACT_VERSION,
        "schema_version": VERSION,
        "level": level,
        "training_count": len(training),
        "numeric": numeric,
        "categories": categories,
        "feature_names": output_names(level, categories),
    }


def validate_artifact(artifact):
    level = artifact.get("level")
    if (
        artifact.get("artifact_version") != ARTIFACT_VERSION
        or artifact.get("schema_version") != VERSION
        or level not in SCHEMA
    ):
        raise ValueError("Unsupported preprocessing artifact")
    categories, numeric = artifact["categories"], artifact["numeric"]
    expected = {name for name, kind in SCHEMA[level].items() if kind == "category"}
    if set(categories) != expected or set(numeric) != set(SCHEMA[level]) - expected:
        raise ValueError("Artifact feature keys do not match the schema")
    for values in categories.values():
        if (
            not isinstance(values, list)
            or len(values) > CATEGORY_LIMIT
            or any(not isinstance(value, str) or not value or len(value) > 100 for value in values)
            or len(set(values)) != len(values)
        ):
            raise ValueError("Invalid artifact vocabulary")
    for stats in numeric.values():
        if (
            set(stats) != {"fill", "center", "scale"}
            or any(
                type(value) not in (int, float) or not isfinite(value) for value in stats.values()
            )
            or stats["scale"] <= 0
        ):
            raise ValueError("Invalid artifact numeric statistics")
    if artifact["feature_names"] != output_names(level, categories):
        raise ValueError("Invalid artifact feature ordering")


def transform(row, artifact):
    """Transform a freshly built row using a frozen training artifact."""
    validate_artifact(artifact)
    values = validate_row(row)["features"]
    if row["level"] != artifact["level"]:
        raise ValueError("Feature level does not match the artifact")
    vector = []
    for name, kind in SCHEMA[row["level"]].items():
        value = values[name]
        if kind == "category":
            categories = artifact["categories"][name]
            vector.extend(float(value == choice) for choice in categories)
            vector.extend(
                [float(value is None), float(value is not None and value not in categories)]
            )
        else:
            stats = artifact["numeric"][name]
            actual = stats["fill"] if value is None else value
            scaled = (actual - stats["center"]) / stats["scale"]
            if not isfinite(scaled):
                raise ValueError("Transformed feature is not finite")
            vector.extend([scaled, float(value is None)])
    return {"id": row["id"], "schema_version": VERSION, "values": vector}
