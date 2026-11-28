# CI risk explanations

Open **CI risk analysis** under a connected repository and enter an imported
commit SHA. Developer, engineering manager and administrator roles can request
a score. The existing CI prediction endpoint returns the probability, model
version, commit SHA and prediction timestamp with an `explanation` object.
Insufficient-data and unavailable responses omit both probability and attribution.

## Reading the attributions

The deployed XGBoost model uses the pinned XGBoost package's native exact
TreeSHAP implementation. Its bias plus the signed feature contributions
reconstructs the raw log-odds. CodePulse applies the binary model link and the
same fitted calibrator used by inference and verifies agreement with the
displayed probability. The signed plot uses the raw attribution scale, so its
bars add to the baseline on that scale. The API reports observed values,
availability timestamps, grouped contributions, and individual encoded columns.
A missing feature is displayed as missing even if preprocessing filled it
with a numeric value.

Logistic regression uses linear SHAP relative to the zero vector in transformed
feature space. Decision trees and random forests use child-minus-parent
probability changes along the selected paths. The majority and historical
baselines use direct rule attribution. Method and units are identified in
the response for each family.

Global importance averages absolute grouped local contributions across the
eligible cross-repository training cohort. The bundled artifact covers 710
attempts. Training rebuilds and checksums the importance artifact for the
published model. An older deployment without a matching artifact can still
return a local explanation.

Feature importance describes model associations. It cannot establish causation.
For the bundled model, only prior build count and prior failure rate have
nonzero global mean attribution in the published cohort. Repository properties
or code changes that supplied no contribution do not appear as reasons.

## Evidence and uncertainty

The explanation summarizes the prior 30 days of verified CI outcomes used by
the feature builder and displays up to five recent attempts. These outcomes
were available before scoring and exclude the requested commit. Review actions
use the available evidence and retain standard CI checks.

The deployed model is experimental. The interface flags fewer than 10 verified
historical attempts, scores within three percentage points of the decision
threshold, influential missing inputs, and measured validation calibration
error of at least 0.10. These thresholds are display rules. The artifact
currently has no validated per-prediction uncertainty interval. The historical
Wilson interval summarizes the observed historical failure rate under a
binomial assumption. Workflow attempts can be correlated, which can limit
that interval's interpretation.
