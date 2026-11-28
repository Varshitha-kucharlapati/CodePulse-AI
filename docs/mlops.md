# CodePulse MLOps

CodePulse uses MLflow for experiment tracking, measured evaluation, artifact storage, and the registry. PostgreSQL controls the model served to each organization and records live predictions. The MLflow operator UI is available at `http://127.0.0.1:5000` with the default local configuration. Use the **Model performance** page in CodePulse for organization-scoped monitoring and approvals.

## Start and reproduce

1. Run `docker compose up -d --build --wait`. This starts PostgreSQL, the API, the worker, the web app, and MLflow 3.18.0. The migration installs organization-scoped deployment history and prediction telemetry. MLflow tracks runs and registry versions in SQLite, and its artifact directory and database share the `mlflow_data` volume. Back up that volume and the PostgreSQL database.
2. In an organization where you are an administrator, open **Model performance**, select **Train candidate**, and confirm. The worker reads the verified reference dataset and pinned training configuration included in the application image. It deduplicates concurrent training requests for the same organization. The API equivalent is `POST /api/v1/organizations/{org}/models/training-jobs`. Poll the job URL returned in the Location header.
3. Inspect the resulting MLflow run and registry entry. Both names use `codepulse-ci-{organization UUID}`. The run records the seed, selected family and parameters, model/schema versions, per-plan and per-estimator metrics, the training-config fingerprint, and a structured dataset input with the manifest SHA-256. The report artifact includes calibration bins, confusion matrices, latency measurements and split composition. The manifest references immutable dataset snapshots and the held-out split hashes.
4. Retrieve `reproduction/` from the run. Install the recorded dependency locks and obtain the dataset build matching `manifest.json`. Reconstruct the source revision by matching the file hashes in `training-source.json`. From that checkout, use `python -m backend.prediction.training --dataset <dataset> --config <config> --artifact <new-artifact-directory> --report <new-report-directory> --monitoring-reference`. Compare model, preprocessing and drift reference checksums and measured scores to the tracked run. Latency depends on the machine and current load.

For native CodePulse processes, install `backend/requirements.txt` and `backend/mlflow-requirements.txt` in the application environment. In a separate environment install the full tracking server with `python -m pip install mlflow==3.18.0`. Start it on loopback with an explicit data directory and a SQLite backend. Set `MLFLOW_TRACKING_URI` in the worker process. Set `CODEPULSE_JOB_ARTIFACTS` to the same absolute directory for the API and worker. Run the current Alembic migration, then start the API with `python -m backend` and the worker with `python -m backend.jobs.worker`. Example server command for Linux:

```sh
mkdir -p .dataset-work/mlflow
mlflow server --host 127.0.0.1 --workers 1 \
  --backend-store-uri sqlite:///.dataset-work/mlflow/tracking.db \
  --allowed-hosts 'localhost:5000,127.0.0.1:5000' \
  --artifacts-destination .dataset-work/mlflow/artifacts
```

On Windows PowerShell, create the same directory and run `Scripts/mlflow.exe` from the separate server environment with the same arguments on one line. For example, set `$env:MLFLOW_TRACKING_URI='http://127.0.0.1:5000'` in the worker terminal. Use the developer setup guide for the web app and database commands.

Compose binds the MLflow UI to loopback. Treat MLflow as an operator service, with access controlled by network and authentication in shared deployments. Naming a run after an organization does not grant tenant isolation in MLflow. The public-facing CodePulse API uses PostgreSQL row-level security. Restrict write access to the registry, artifact storage, and shared candidate directory to trusted operators and training jobs. [MLflow server and artifact storage](https://mlflow.org/docs/latest/tracking/server/)

## Approve, promote, and roll back

Successful training registers the selected candidate’s immutable CodePulse-format bundle in MLflow. A retraining run with the same content-derived model version reuses that registry version and retains its own experiment results. The bundle includes the estimator, transformations, schema, training config, explainer metadata and training distribution. CodePulse loads the verified local copy of that bundle. The worker writes the shared artifact directory and the Compose API mounts it read-only. Keep both that cache and MLflow artifacts. If the cache is lost, restore the exact registered `bundle/` files from the version’s artifact source into `<artifact-root>/<organization UUID>/<original job UUID>/model/` and verify the registered SHA-256 values.

The candidate must pass **all** predeclared rules on the unseen-repository holdout for the exact estimator and frozen threshold. The cohort needs at least 30 attempts and five outcomes of each class. Average precision must exceed failure prevalence. Brier score must be at or below the holdout prevalence benchmark. Recall must be at least 10%. The chronological experiment remains available in MLflow for comparison. Its independently selected model supplies a separate set of metrics.

An administrator then uses **Deployment approvals**, supplies a reason, reviews the target, and confirms. The backend validates the bundle and records the approving actor, target, reason, and generation. A stale generation is rejected so concurrent approvals cannot silently overwrite each other. CodePulse inference, GitHub automation, and release risk resolve the same organization deployment on their next request. MLflow registry edits and retraining never change the production pointer.

Rollback restores a previously approved version or the default bundle. The default is the shipped experimental artifact unless the operator has configured both `CODEPULSE_MODEL_DIRECTORY` and an independently verified `CODEPULSE_MODEL_METADATA_SHA256`. Hold these settings stable when relying on the default as a rollback target. The same review and audit trail apply to rollback. Deployments do not change GitHub rules, application release settings, or infrastructure deployment decisions.

## Read monitoring correctly

- **Prediction statistics** show request count, mean probability, probability histogram, and p50/p95 local inference latency. They include successful scored requests whether or not an outcome is known. Latency includes transformation and scoring. Request processing, SHAP, and network time are excluded.
- **Input drift** compares the two inputs used by the current CI model with the model version’s training-only histogram. It tracks missing values as a distinct bucket. With at least 30 schema-compatible predictions, a population stability index of 0.25 or more flags a distribution change. The flag is a heuristic and does not establish model degradation. A bundle without a verified training reference shows an unavailable state.
- **Verified performance** uses one forecast per model, repository and commit in the selected window. It joins the first GitHub Actions attempt for the exact SHA and repository to that forecast. The attempt must start after both snapshot time and prediction logging, within seven days of snapshot time, and finish with a verified success or failure. The UI reports verified and unmatched counts. An unfinished or canceled first attempt, missing sync history, or a build that started before the forecast leaves the case unmatched. With one outcome class, metrics have limited evidence and ROC-AUC is unavailable.

GitHub repository synchronization imports the outcome evidence. Refreshing the dashboard after sync computes the updated measured cohort. The dashboard groups by one immutable model version and uses up to the most recent 5,000 scored requests in its window. It does not count earlier records without model telemetry or retrospective release comparisons as live forecasts. Production prediction events and feature snapshots stay in CodePulse’s tenant-scoped database.

For an end-to-end tracking check, set `CODEPULSE_TEST_POSTGRES=1` and run `python -m pytest -q testing/test_versioned_api.py`. To exercise the HTTP server and artifact uploads, also set `CODEPULSE_TEST_MLFLOW_URL` to a disposable MLflow server. This test creates an experiment and model version in that server.

## Intended use and limitations

CodePulse predicts failure of a GitHub Actions build attempt as advice for developers and reviewers. It does not predict software defects or decide whether to merge or deploy. The reference release uses prior verified CI failure rate and build count over 30 days. It requires available outcomes on the repository, and the training data represents a small set of public projects. The shipped model recorded zero recall at its chosen threshold on the unseen-repository holdout, so reproducing that candidate fails the promotion checks. Any future promotion needs fresh evidence and human review. Monitoring coverage depends on when CodePulse issues its forecast, which workflows a repository runs, and how much outcome history it can import.
