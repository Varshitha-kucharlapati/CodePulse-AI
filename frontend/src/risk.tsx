import { useState, type FormEvent } from "react";
import { api } from "./auth";

type Factor = {
  feature: string;
  kind: string;
  value: number | string | null;
  available_at: string | null;
  contribution: number;
};

export type Risk = {
  failure_probability: number;
  model_version: string;
  commit_sha: string;
  prediction_at: string;
  threshold: number;
  explanation: {
    method: string;
    scale: string;
    baseline: number;
    raw_output: number;
    factors: Factor[];
    major_factors: string[];
    history: {
      window_days: number;
      build_count: number;
      failure_count: number;
      failure_rate: number;
      recent_attempts: {
        run_attempt: string;
        commit_sha: string;
        outcome: string;
        available_at: string;
      }[];
    };
    uncertainty: {
      warnings: string[];
      historical_rate_wilson_95_interval: [number, number] | null;
      validation_rows: number | null;
      validation_ece: number | null;
      distance_to_threshold: number;
    };
    recommended_actions: string[];
  };
  global_importance: {
    sample_count: number;
    features: { feature: string; mean_absolute_contribution: number }[];
  } | null;
};

const labels: Record<string, string> = {
  prior_builds_30d: "Prior builds in 30 days",
  prior_build_failure_rate_30d: "Prior build failure rate in 30 days",
  prior_line_coverage: "Prior line coverage",
  repo_age_days: "Repository age in days",
  python_complexity_delta: "Change in Python complexity",
};
const methods: Record<string, string> = {
  tree_shap: "TreeSHAP",
  linear_shap_zero_reference: "Linear SHAP against the zero vector",
  tree_path_probability: "Tree path contributions",
  baseline_rule: "Baseline rule",
};
const warnings: Record<string, string> = {
  experimental_model:
    "Experimental estimate. Use CI results for merge decisions.",
  prediction_interval_unavailable:
    "A prediction-level uncertainty interval is unavailable.",
  limited_build_history:
    "Fewer than 10 verified prior builds support this score.",
  near_decision_threshold:
    "The score is within 3 percentage points of the model threshold.",
  missing_inputs_influence_score: "Missing input values influenced this score.",
  validation_calibration_error:
    "Validation showed substantial differences between predicted and observed failure rates.",
};
const label = (key: string) => labels[key] ?? key.replaceAll("_", " ");
const pct = (value: number) => (100 * value).toFixed(2) + "%";

function Bars({
  items,
  maximum,
}: {
  items: { label: string; value: number; detail?: string }[];
  maximum: number;
}) {
  return (
    <ul className="risk-bars">
      {items.map((item) => (
        <li key={item.label}>
          <span>
            {item.label}
            {item.detail && ` · ${item.detail}`}
          </span>
          <span className="risk-bar-track" aria-hidden="true">
            <span
              className={item.value < 0 ? "risk-bar-down" : "risk-bar-up"}
              style={{
                width: `${(100 * Math.abs(item.value)) / (maximum || 1)}%`,
              }}
            />
          </span>
          <strong>{item.value.toFixed(4)}</strong>
        </li>
      ))}
    </ul>
  );
}

function RiskResult({ result }: { result: Risk }) {
  const { explanation: detail, global_importance: global } = result;
  const unit =
    detail.scale === "raw_log_odds"
      ? "raw log-odds"
      : "uncalibrated probability";
  const absolute = Math.max(
    0,
    ...detail.factors.map((factor) => Math.abs(factor.contribution)),
  );
  return (
    <section aria-label="CI risk result">
      <h3>Predicted CI failure risk</h3>
      <p>
        <strong>{pct(result.failure_probability)}</strong> · Threshold{" "}
        {pct(result.threshold)}
      </p>
      <p>
        Model <code>{result.model_version}</code> ·{" "}
        <time dateTime={result.prediction_at}>
          {new Date(result.prediction_at).toLocaleString()}
        </time>
      </p>
      <p>
        Commit <code>{result.commit_sha}</code>
      </p>
      <h4>Major contributors</h4>
      <p>
        {detail.major_factors.map(label).join(", ") ||
          "No individual feature shifted the score from its baseline."}
      </p>
      <p>
        {methods[detail.method] ?? detail.method} · {unit}. Baseline{" "}
        {detail.baseline.toFixed(4)} moves to {detail.raw_output.toFixed(4)}{" "}
        before calibration.
      </p>
      <p>
        Feature importance describes model associations. It cannot establish
        what caused a build failure.
      </p>
      {[1, -1].map((direction) => {
        const factors = detail.factors.filter(
          (factor) => factor.contribution * direction > 0,
        );
        return (
          <section key={direction}>
            <h4>
              {direction > 0
                ? "Increases modeled risk"
                : "Decreases modeled risk"}
            </h4>
            {factors.length > 0 ? (
              <Bars
                maximum={absolute}
                items={factors.map((factor) => ({
                  label: label(factor.feature),
                  detail:
                    factor.value === null
                      ? "missing input"
                      : factor.kind === "rate"
                        ? pct(Number(factor.value))
                        : String(factor.value),
                  value: factor.contribution,
                }))}
              />
            ) : (
              <p>No contributing features in this direction.</p>
            )}
          </section>
        );
      })}
      <h4>Historical evidence</h4>
      <p>
        {detail.history.failure_count} failures across{" "}
        {detail.history.build_count} verified attempts (
        {pct(detail.history.failure_rate)}) in the preceding{" "}
        {detail.history.window_days} days.
      </p>
      <details>
        <summary>Recent workflow attempts</summary>
        <ul>
          {detail.history.recent_attempts.map((run) => (
            <li key={run.run_attempt}>
              Run {run.run_attempt} · {run.outcome} ·{" "}
              <code>{run.commit_sha.slice(0, 12)}</code> ·{" "}
              <time dateTime={run.available_at}>
                {new Date(run.available_at).toLocaleString()}
              </time>
            </li>
          ))}
        </ul>
      </details>
      <h4>Prediction uncertainty</h4>
      <ul>
        {detail.uncertainty.warnings.map((warning) => (
          <li key={warning}>
            {warnings[warning] ?? warning.replaceAll("_", " ")}
          </li>
        ))}
      </ul>
      {detail.uncertainty.historical_rate_wilson_95_interval && (
        <p>
          Historical failure rate, 95% Wilson interval under a binomial
          assumption ·{" "}
          {detail.uncertainty.historical_rate_wilson_95_interval
            .map(pct)
            .join(" to ")}
          .
        </p>
      )}
      {detail.uncertainty.validation_ece !== null && (
        <p>
          Validation calibration error ·{" "}
          {pct(detail.uncertainty.validation_ece)} across{" "}
          {detail.uncertainty.validation_rows} attempts.
        </p>
      )}
      <h4>Preventive actions</h4>
      <ul>
        {detail.recommended_actions.map((action) => (
          <li key={action}>{action}</li>
        ))}
      </ul>
      <details>
        <summary>Global feature importance</summary>
        {global ? (
          <>
            <p>
              Mean absolute contribution in {unit} across {global.sample_count}{" "}
              training attempts.
            </p>
            <Bars
              maximum={Math.max(
                0,
                ...global.features.map(
                  (factor) => factor.mean_absolute_contribution,
                ),
              )}
              items={global.features.map((factor) => ({
                label: label(factor.feature),
                value: factor.mean_absolute_contribution,
              }))}
            />
          </>
        ) : (
          <p>Global importance is unavailable for this model version.</p>
        )}
      </details>
    </section>
  );
}

export function RiskAnalysis({
  path,
  standalone = false,
  sha = "",
}: {
  path: string;
  standalone?: boolean;
  sha?: string;
}) {
  const [risk, setRisk] = useState<Risk>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function predict(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setRisk(undefined);
    setError("");
    setBusy(true);
    try {
      setRisk(
        await api<Risk>(path + "/predictions/ci-failure", "POST", {
          commit_sha: data.get("commit_sha"),
        }),
      );
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : "CI risk is unavailable.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="risk-analysis" open={standalone || undefined}>
      <summary>CI risk analysis</summary>
      <form onSubmit={predict}>
        <label>
          Commit SHA
          <input
            required
            name="commit_sha"
            defaultValue={sha}
            pattern="([a-f0-9]{40}|[a-f0-9]{64})"
          />
        </label>
        <button disabled={busy}>
          {busy ? "Analyzing…" : "Analyze CI risk"}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {risk && <RiskResult result={risk} />}
    </details>
  );
}
