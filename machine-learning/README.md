# Machine learning feature preparation

The feature builder and transformer live in `backend.features` so that training and production inference use the same implementation. The module uses Python 3.12's standard library.

- [Feature dictionary and point-in-time contract](../docs/features.md)
- [Dataset and split generation](../data-processing/README.md)

From the repository root, build features, fit an artifact using the training assignments, and apply that artifact to any compatible row.

```sh
python -m backend.features build --input evidence.jsonl --output features.jsonl
python -m backend.features fit --input features.jsonl --splits splits.jsonl --output preprocessing.json
python -m backend.features transform --input features.jsonl --artifact preprocessing.json --output vectors.jsonl
```

Use `--level file` with both `build` and `fit` to work with file rows. Assign each file the fold of its parent commit. Use `--no-scale` when fitting a model that does not need standard scaling. Store the fitted JSON and its ordered `feature_names` with the trained model. Production uses `build_features` and `transform` directly and loads that same JSON artifact.

## CI prediction

- [Training, deployment, and API](../docs/ci-prediction.md)
- [Measured evaluation report](ci-evaluation.md)

## Experimental embeddings

- [Experiment setup and methodology](../docs/deep-experiment.md)
- [Measured embedding evaluation](deep-evaluation.md)
