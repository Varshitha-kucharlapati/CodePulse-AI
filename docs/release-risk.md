# Release risk and failure diagnosis

Open **Release risk and diagnosis** under a connected repository. Enter imported
current and previous release commit SHAs. Supply an earlier release SHA to
compare dependency impact over two release intervals. A configured local Git
mirror enables static Python analysis. Git, log and coverage evidence gaps
appear in the assessment.

The authenticated endpoint is
`POST /api/organizations/{organization_id}/repositories/{repository_id}/release-risk`.
It accepts `current_sha`, `previous_sha`, and optional `previous_base_sha`,
`current_log_excerpts`, `current_coverage`, `previous_coverage`, and `policy`.
Coverage is caller-supplied evidence for an imported completed build and carries
`build_id`, `line_fraction` in the range 0–1, and timezone-aware `observed_at`.
It is aggregate line coverage. Whether individual changed functions were
exercised remains unknown. Log objects contain an imported failed `build_id`
and an `excerpt`. Remove sensitive values before submission. The service also
checks stored failure records and imported test results. Excerpts are processed
transiently and raw messages are omitted from the response.

Current CI scoring uses evidence available at assessment time and excludes
the current SHA. The previous CI score uses strictly point-in-time evidence
available when the previous commit was created in Git. Late imports can make
that score unavailable. Observed CI and test results for both release SHAs
are shown separately as of the assessment. Probability, coverage and
dependency differences require both corresponding inputs. Test differences
require imported, nonempty results on both sides.

## Advisory policy and historical check

A verified failed build or failed test makes an assessment high risk. With
historically supported bands, scores at or above the high threshold also
produce high risk. Low requires a score below the low threshold, a completed
successful build, complete imported test evidence, adequate coverage and history,
and absence of structural or prediction flags. Intermediate or incomplete
evidence is reported as moderate or insufficient evidence. Every response
includes the threshold settings and the reasons applied. The endpoint
does not perform deployment actions.

Default model bands use 0.05 and the trained model's frozen decision threshold
of 0.13668432578422138. Default evidence thresholds are 20% module criticality,
10 affected consumers, 80% aggregate line coverage, and 10 verified historical
attempts. Criticality is the fraction of other Python modules directly depending
on a module. Structural and coverage thresholds are operational heuristics.
The dataset provides CI outcomes for probability-band evaluation and does not
provide sufficient evidence to validate the combined release policy.

The locked unseen-repository cohort contained 80 builds. The low probability
band contained 66 builds and all 10 failures. The moderate band contained eight
builds and no failures, and the high band contained six builds and no failures.
These bands failed to separate observed risk. The API displays the score and
band as experimental and disables probability-based low and high categories
for this policy. It applies the same restriction when custom thresholds lack
matching evaluation. With an unsupported policy, a verified failure can
still yield high, and a successful build plus an available score can yield
moderate. Other cases return insufficient evidence.

Reproduce the locked historical check from the repository root:

```text
python -m backend.release.validation --output backend/release/threshold-validation.json
```

Use `--policy path/to/policy.json` for configured thresholds. The API can load
a matching generated report via `CODEPULSE_RELEASE_VALIDATION`. A report is
matched to the policy and model checksums. The locked cohort checks whether
observed rates are ordered, and its size limits the conclusions. Repeated
adjustments to thresholds on this same cohort would invalidate its use as an
independent check.

## Diagnosis

The ranking prioritizes changed modules cited by stack frames and changed
modules linked to failing tests through the dependency graph. Error classes
and failed test names act as secondary leads. The evidence score counts
distinct signal types and has no probability interpretation. Similar verified
builds share a stored fingerprint or failed test. This is a narrow lookup and
unavailable logs or test artifacts can prevent a match.

The module reports hypotheses and keeps confirmed diagnoses separate. A
human must investigate and confirm the cause. Recommended actions include
reviewing cited functions, investigating changed dependencies and manifests,
running regressions, inspecting similar failures, and requesting manual
approval where the evidence warrants it.
