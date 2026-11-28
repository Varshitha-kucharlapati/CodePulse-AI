# Technical interview preparation

### What problem does CodePulse solve?

Reviewers have to connect a change to its CI evidence, downstream Python modules and regression tests. CodePulse links those records by repository and commit SHA. Its main feature is an advisory test plan under an estimated runtime budget.

### How do you keep a CI feature from leaking the label?

An observation can contribute only if it was available strictly before the prediction timestamp. The builder excludes all attempts of the current SHA. The splits group repeated commits and enforce chronological label cutoffs, and preprocessing learns only from training data. Current status, duration and failed-test counts stay outside model inputs.

### Which inputs affect the bundled prediction?

Only the count of completed verified outcomes and their failure rate over the previous 30 days. The broader schema supports source and test features. This model stops when it has no eligible prior outcome.

### Which model won, and did it beat the baselines?

The chronological validation selected a decision tree. Repository-disjoint validation selected XGBoost. The frozen XGBoost threshold caught zero of ten failures on the unseen repository and generated six false alarms. Its average precision was 0.1188 against the historical baseline's 0.1882. That observed result fails the promotion gate. The two validation selections came from separate experiments. [Full evaluation](../machine-learning/ci-evaluation.md)

### Why is the unseen-repository check warm-start?

No rows from the test repository are used to fit, tune, calibrate or select the model. At prediction time, previously completed and available outcomes from that same repository can supply features. A true cold-start repository with zero history gets an insufficiency response.

### How does an explanation stay consistent with the forecast?

Native XGBoost TreeSHAP values sum with the bias to the raw margin. The service applies the binary link and the fitted sigmoid calibrator to this reconstruction and checks it against the prediction. The plot uses raw attribution units. Features with no demonstrated contribution do not become narrative risk factors.

### How does budget allocation handle mandatory and overlapping tests?

Reserve mandatory estimated cost, then greedily select the greatest marginal utility per millisecond that fits. Reward new historical module coverage and adjust utility with dependency impact, recency, reliability and criticality. Return explicit infeasibility when mandatory tests exceed the budget. Flag low evidence so the reviewer can increase coverage. The estimate excludes scheduling and process overhead.

### What did the optimizer experiment establish?

In three controlled changes with five measured failures, the optimizer detected two failures with 58 ms mean measured test time and covered the named critical modules. Dependency-only ranking detected three failures at 61.7 ms and covered 83.33% of the critical modules. In historical replay, 3,000 ms estimated cost corresponded to 6,273 ms observed. These are small experiments that expose the trade-off and estimation error. [Replay reports](regression-selection.md)

### What enforces tenant isolation?

FastAPI checks role and membership and starts a transaction scoped to an organization and actor. PostgreSQL row-level security fences tenant rows. Composite foreign keys bind references to the correct organization and repository. The production service login has restricted role memberships rather than database ownership. Integration tests exercise cross-organization denial.

### How do GitHub events and synchronization avoid duplicate work?

Sync uses stable provider identifiers, selective watermarks and bounded retries. The signed webhook path deduplicates delivery IDs; database locks coordinate queued jobs. Missing artifacts and rate limits become explicit gaps. Checks are advisory and comments require authorization.

### How do you keep imported code and model artifacts safe?

Python AST analysis reads Git objects and performs no code execution. Controlled pytest runs use a restricted disposable Docker sandbox. Model artifacts are checked against trusted metadata and loaded through supported model formats. GitHub credentials stay on the server. [Security review](security-review.md)

### What would you improve first?

Collect prospective evidence across more independent repositories and verified test failures with reliable timing and coverage. Compare against the historical baseline on new frozen holdouts and measure missed critical failures and observed budget exceedance. Promote a replacement only after the evaluation gates and human approval.
