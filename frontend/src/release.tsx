import { useState, type FormEvent } from "react";
import { api } from "./auth";
import { useResource, type Page } from "./ui";

type Release = {
  commit_sha: string;
  category: string;
  reasons: string[];
  probability_band: string | null;
  prediction: {
    failure_probability?: number;
    reason?: string;
    model_version?: string;
    prediction_at?: string;
    history?: { build_count: number; failure_count: number };
    uncertainty?: { warnings: string[] };
  };
  structure: {
    changed: { module: string; criticality: number }[];
    affected_module_count: number;
    dependency_files_changed: string[];
  } | null;
  structure_issue: string | null;
  test_summary: {
    successes: number;
    failures: number;
    executed_tests: number;
    failed_tests: number;
  };
  coverage: { line_fraction: number } | null;
  diagnosis_status: string;
  root_cause_hypotheses: {
    kind: string;
    subject: string;
    evidence_score: number;
    evidence: { signal: string; source_id: string }[];
  }[];
  builds: {
    build_id: string;
    run_id: string;
    attempt: number;
    conclusion: string;
    failed_tests: { id: string; name: string }[];
  }[];
  historical_similar_failures: {
    build_id: string;
    run_id: string;
    attempt: number;
    shared_failed_test: boolean;
    shared_failure_fingerprint: boolean;
  }[];
  recommended_actions: string[];
};

type Assessment = {
  current: Release;
  previous: Release;
  threshold_validation: {
    status: string;
    ordered_observed_failure_rates?: boolean;
    bands?: Record<string, { builds: number; failures: number }>;
  };
  comparison: {
    failure_probability_delta: number | null;
    failed_test_record_delta: number | null;
    affected_module_delta: number | null;
    line_coverage_delta: number | null;
  };
};

const readable = (value: string) => value.replaceAll("_", " ");
const percent = (value: number) => (value * 100).toFixed(2) + "%";

function Evidence({ title, release }: { title: string; release: Release }) {
  const prediction = release.prediction;
  return (
    <section aria-label={title}>
      <h3>{title}</h3>
      <p>
        <strong>{readable(release.category)}</strong> ·{" "}
        <code>{release.commit_sha}</code>
      </p>
      <ul>
        {release.reasons.map((reason) => (
          <li key={reason}>{readable(reason)}</li>
        ))}
      </ul>
      <h4>CI and coverage evidence</h4>
      {prediction.failure_probability === undefined ? (
        <p>
          CI probability unavailable ·{" "}
          {readable(prediction.reason ?? "insufficient evidence")}
        </p>
      ) : (
        <p>
          Predicted CI failure {percent(prediction.failure_probability)} ·{" "}
          {prediction.model_version} ·{" "}
          {prediction.prediction_at &&
            new Date(prediction.prediction_at).toLocaleString()}
          {release.probability_band &&
            ` · ${release.probability_band} probability band`}
        </p>
      )}
      {prediction.history && (
        <p>
          {prediction.history.failure_count} historical failures across{" "}
          {prediction.history.build_count} verified attempts.
        </p>
      )}
      {prediction.uncertainty && (
        <ul>
          {prediction.uncertainty.warnings.map((warning) => (
            <li key={warning}>{readable(warning)}</li>
          ))}
        </ul>
      )}
      <p>
        {release.test_summary.successes} successful builds ·{" "}
        {release.test_summary.failures} failed builds ·{" "}
        {release.test_summary.executed_tests} executed test records ·{" "}
        {release.test_summary.failed_tests} failed test records
      </p>
      <p>
        {release.coverage
          ? `Reported line coverage ${percent(release.coverage.line_fraction)}`
          : "Line coverage unavailable"}
      </p>
      {release.structure ? (
        <>
          <p>
            {release.structure.affected_module_count} dependent Python modules.
          </p>
          <ul>
            {release.structure.changed.map((module) => (
              <li key={module.module}>
                <code>{module.module}</code> · criticality{" "}
                {percent(module.criticality)}
              </li>
            ))}
          </ul>
          {release.structure.dependency_files_changed.length > 0 && (
            <p>
              Dependency files changed ·{" "}
              {release.structure.dependency_files_changed.join(", ")}
            </p>
          )}
        </>
      ) : (
        <p>
          Change analysis unavailable ·{" "}
          {readable(release.structure_issue ?? "unknown")}
        </p>
      )}
      <h4>Failure diagnosis</h4>
      {release.root_cause_hypotheses.length ? (
        <>
          <p>Ranked hypotheses require investigation and confirmation.</p>
          <ol>
            {release.root_cause_hypotheses.map((item) => (
              <li key={item.kind + ":" + item.subject}>
                <strong>{item.subject}</strong> · {readable(item.kind)} ·
                evidence score {item.evidence_score}
                <ul>
                  {item.evidence.map((signal) => (
                    <li key={signal.signal + signal.source_id}>
                      {readable(signal.signal)} · {signal.source_id}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p>{readable(release.diagnosis_status)}</p>
      )}
      {release.historical_similar_failures.length > 0 && (
        <details>
          <summary>Similar verified CI failures</summary>
          <ul>
            {release.historical_similar_failures.map((item) => (
              <li key={item.build_id}>
                Run {item.run_id}, attempt {item.attempt}
                {item.shared_failed_test && " · shared failed test"}
                {item.shared_failure_fingerprint && " · shared fingerprint"}
              </li>
            ))}
          </ul>
        </details>
      )}
      {release.builds.length > 0 && (
        <details>
          <summary>Build and test evidence</summary>
          <ul>
            {release.builds.map((build) => (
              <li key={build.build_id}>
                Run {build.run_id}, attempt {build.attempt} · {build.conclusion}{" "}
                · <code>{build.build_id}</code>
                {build.failed_tests.length > 0 && (
                  <ul>
                    {build.failed_tests.map((failure) => (
                      <li key={failure.id}>{failure.name}</li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {release.recommended_actions.length > 0 && (
        <>
          <h4>Recommended actions</h4>
          <ul>
            {release.recommended_actions.map((action) => (
              <li key={action}>{action}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function ReleaseRisk({
  path,
  standalone = false,
  diagnosis = false,
  sha = "",
  build = "",
}: {
  path: string;
  standalone?: boolean;
  diagnosis?: boolean;
  sha?: string;
  build?: string;
}) {
  const builds = useResource<
    Page<{ id: string; conclusion: string | null; external_run_id: string }>
  >(diagnosis ? path + "/builds?limit=100" : null);
  const [result, setResult] = useState<Assessment>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setResult(undefined);
    setError("");
    setBusy(true);
    try {
      if (data.excerpt && !data.log_build)
        throw new Error(
          "Provide the failed build ID before adding a log excerpt.",
        );
      function coverage(release: string) {
        const id = data[release + "_coverage_build"];
        const percent = data[release + "_coverage_percent"];
        const observed = data[release + "_coverage_observed"];
        if (!id && !percent && !observed) return null;
        if (!id || !percent || !observed)
          throw new Error(
            "Coverage requires a build ID, a percentage and an observation time.",
          );
        return {
          build_id: id,
          line_fraction: Number(percent) / 100,
          observed_at: new Date(String(observed)).toISOString(),
        };
      }
      setResult(
        await api<Assessment>(path + "/release-risk", "POST", {
          current_sha: data.current_sha,
          previous_sha: data.previous_sha,
          previous_base_sha: data.previous_base_sha || null,
          current_coverage: coverage("current"),
          previous_coverage: coverage("previous"),
          current_log_excerpts:
            data.log_build && data.excerpt
              ? [{ build_id: data.log_build, excerpt: data.excerpt }]
              : [],
        }),
      );
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Release assessment unavailable.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="risk-analysis" open={standalone || undefined}>
      <summary>
        {diagnosis
          ? "Investigate a failed release"
          : "Release risk and diagnosis"}
      </summary>
      <p>Use this assessment alongside CI checks and human release review.</p>
      <form onSubmit={submit}>
        <label>
          Current release SHA
          <input
            name="current_sha"
            defaultValue={sha}
            required
            pattern="[a-f0-9]{40}|[a-f0-9]{64}"
          />
        </label>
        <label>
          Previous release SHA
          <input
            name="previous_sha"
            required
            pattern="[a-f0-9]{40}|[a-f0-9]{64}"
          />
        </label>
        <label>
          Earlier release SHA (optional)
          <input name="previous_base_sha" pattern="[a-f0-9]{40}|[a-f0-9]{64}" />
        </label>
        <details open={diagnosis || undefined}>
          <summary>Add a failed-build log excerpt</summary>
          <label>
            Failed build record ID
            <input
              name="log_build"
              defaultValue={build}
              list={diagnosis ? "failed-release-builds" : undefined}
            />
            {diagnosis && (
              <datalist id="failed-release-builds">
                {builds.data?.items
                  .filter((row) => row.conclusion === "failure")
                  .map((row) => (
                    <option key={row.id} value={row.id}>
                      CI run {row.external_run_id}
                    </option>
                  ))}
              </datalist>
            )}
          </label>
          <label>
            Error excerpt with sensitive values removed
            <textarea name="excerpt" maxLength={24000} />
          </label>
        </details>
        <details>
          <summary>Add measured line coverage</summary>
          {["current", "previous"].map((release) => (
            <fieldset className="stack mb-3" key={release}>
              <legend className="font-semibold capitalize">
                {release} release
              </legend>
              <label>
                Build record ID
                <input name={release + "_coverage_build"} />
              </label>
              <label>
                Line coverage percent
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  name={release + "_coverage_percent"}
                />
              </label>
              <label>
                Coverage observed at (local time)
                <input
                  type="datetime-local"
                  name={release + "_coverage_observed"}
                />
              </label>
            </fieldset>
          ))}
        </details>
        <button disabled={busy}>
          {busy ? "Comparing…" : "Compare releases"}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <h3>Historical threshold check</h3>
          <p>
            {readable(result.threshold_validation.status)}
            {result.threshold_validation.ordered_observed_failure_rates ===
              false &&
              " · Observed failure rates did not increase across probability bands."}
          </p>
          {result.threshold_validation.bands && (
            <ul>
              {Object.entries(result.threshold_validation.bands).map(
                ([band, value]) => (
                  <li key={band}>
                    {band} band · {value.failures} failures in {value.builds}{" "}
                    builds
                  </li>
                ),
              )}
            </ul>
          )}
          <h3>Change from the previous release</h3>
          <p>
            CI probability difference ·{" "}
            {result.comparison.failure_probability_delta === null
              ? "unavailable"
              : `${(result.comparison.failure_probability_delta * 100).toFixed(2)} percentage points`}
          </p>
          <p>
            Failed test record difference ·{" "}
            {result.comparison.failed_test_record_delta ?? "unavailable"} ·
            Dependent module difference ·{" "}
            {result.comparison.affected_module_delta ?? "unavailable"}
          </p>
          <Evidence title="Current release" release={result.current} />
          <Evidence title="Previous release" release={result.previous} />
        </>
      )}
    </details>
  );
}
