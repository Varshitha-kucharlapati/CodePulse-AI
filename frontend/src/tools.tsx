import { ArrowRight, GitCompare, Timer } from "lucide-react";
import { useState } from "react";
import {
  Bar,
  BarChart,
  Cell,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "./auth";
import { Form } from "./account";
import { Button } from "./components/ui/button";
import { Heading, type Commit } from "./pages";
import type { Risk } from "./risk";
import {
  Badge,
  DataTable,
  Empty,
  Notice,
  Skeleton,
  date,
  human,
  pct,
  useCursor,
  useResource,
  type Page,
} from "./ui";

const shaPattern = "([a-f0-9]{40}|[a-f0-9]{64})";

function Range({
  repoPath,
  base = "",
  head = "",
}: {
  repoPath: string;
  base?: string;
  head?: string;
}) {
  const commits = useResource<Page<Commit>>(repoPath + "/commits?limit=25");
  return (
    <>
      <label>
        Previous commit SHA
        <input
          name="base_sha"
          list="known-commits"
          required
          pattern={shaPattern}
          defaultValue={base}
          placeholder="Full base commit SHA"
        />
      </label>
      <label>
        Current commit SHA
        <input
          name="head_sha"
          list="known-commits"
          required
          pattern={shaPattern}
          defaultValue={head}
          placeholder="Full head commit SHA"
        />
      </label>
      <datalist id="known-commits">
        {commits.data?.items.map((commit) => (
          <option value={commit.sha} key={commit.id}>
            {commit.message.split("\n")[0]}
          </option>
        ))}
      </datalist>
    </>
  );
}

type AnalyzedFile = {
  path: string;
  added_lines: number | null;
  deleted_lines: number | null;
  churn: number | null;
  test_file: boolean;
  current: { status: string; maintainability_index?: number };
  changed_functions: { id: string; change: string }[] | null;
  dependency_changes?: { added: string[]; removed: string[] };
};
type Analysis = {
  status: string;
  issues: string[];
  summary: Record<string, number> | null;
  files: AnalyzedFile[];
  created_at: string;
};

export function SourceAnalysis({
  repoPath,
  base,
  head,
}: {
  repoPath: string;
  base?: string;
  head?: string;
}) {
  const [result, setResult] = useState<Analysis>();
  const [file, setFile] = useState<AnalyzedFile>();
  const [savedOnly, setSavedOnly] = useState(false);
  return (
    <>
      <Heading
        title="Source code analysis"
        description="Compare two Git revisions for churn, changed functions and Python dependencies."
      />
      <div className="stack">
        <section className="panel">
          <h2>Commit comparison</h2>
          <Form
            label={savedOnly ? "Load saved analysis" : "Analyze source changes"}
            action={async (values) => {
              setResult(undefined);
              setFile(undefined);
              const payload = {
                base_sha: String(values.get("base_sha")),
                head_sha: String(values.get("head_sha")),
              };
              setResult(
                await api<Analysis>(
                  repoPath +
                    "/analysis" +
                    (savedOnly ? "?" + new URLSearchParams(payload) : ""),
                  savedOnly ? "GET" : "POST",
                  savedOnly ? undefined : payload,
                ),
              );
            }}
          >
            <Range repoPath={repoPath} base={base} head={head} />
            <label className="flex items-center gap-2">
              <input
                className="size-4"
                type="checkbox"
                checked={savedOnly}
                onChange={(e) => setSavedOnly(e.target.checked)}
              />
              Load a previously saved comparison
            </label>
          </Form>
        </section>
        {result && (
          <>
            <section className="panel">
              <h2>
                Comparison result <Badge value={result.status} />
              </h2>
              <p>Created {date(result.created_at)}</p>
              {result.summary && (
                <dl className="metric-strip">
                  {Object.entries(result.summary).map(([key, value]) => (
                    <div key={key}>
                      <dt>{human(key)}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                </dl>
              )}
              {result.issues.length > 0 && (
                <p>
                  Analysis limitations · {result.issues.map(human).join(", ")}
                </p>
              )}
            </section>
            <DataTable
              caption="Changed files"
              empty="No files in this comparison"
              rows={result.files.map((row, index) => ({
                ...row,
                id: `${row.path}:${index}`,
              }))}
              search={(r) => r.path}
              columns={[
                {
                  title: "File",
                  render: (r) => (
                    <Button variant="ghost" onClick={() => setFile(r)}>
                      <code>{r.path}</code>
                    </Button>
                  ),
                  sort: (r) => r.path,
                },
                {
                  title: "Changes",
                  render: (r) =>
                    r.added_lines === null
                      ? "Unavailable"
                      : `+${r.added_lines} / −${r.deleted_lines}`,
                  sort: (r) => r.churn ?? -1,
                },
                {
                  title: "Analysis",
                  render: (r) => <Badge value={r.current.status} />,
                  sort: (r) => r.current.status,
                },
                {
                  title: "Functions",
                  render: (r) => r.changed_functions?.length ?? "Unavailable",
                  sort: (r) => r.changed_functions?.length ?? -1,
                },
              ]}
            />
            {file && (
              <section className="panel">
                <h2>
                  <code>{file.path}</code>
                </h2>
                <div className="grid-pair">
                  <div>
                    <h3>Changed functions</h3>
                    {file.changed_functions?.length ? (
                      <ul>
                        {file.changed_functions.map((fn) => (
                          <li key={fn.id}>
                            <code>{fn.id}</code> · {fn.change}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p>
                        {file.changed_functions === null
                          ? "Unavailable"
                          : "None reported"}
                      </p>
                    )}
                  </div>
                  <div>
                    <h3>Dependency changes</h3>
                    {file.dependency_changes ? (
                      <p>
                        Added{" "}
                        {file.dependency_changes.added.join(", ") || "none"} ·
                        Removed{" "}
                        {file.dependency_changes.removed.join(", ") || "none"}
                      </p>
                    ) : (
                      <p>Unavailable</p>
                    )}
                  </div>
                </div>
              </section>
            )}
          </>
        )}
      </div>
    </>
  );
}

type Recommendation = {
  test_id: string;
  name: string;
  mandatory: boolean;
  failure_probability: number | null;
  affected_modules: string[];
  features: {
    estimated_duration_ms: number;
    observed_flaky: boolean;
    failure_frequency: number | null;
    historical_coverage: string[];
  };
};
type Selection = {
  status: string;
  method: string;
  budget_ms: number;
  estimated_selected_ms: number;
  estimated_suite_ms: number;
  mandatory_required_ms: number;
  selected: Recommendation[];
  unselected: { test_id: string; name: string; mandatory: boolean }[];
  omitted_count: number;
  uncertainty: string[];
  estimated_wider_budget_ms: number | null;
};

export function Optimizer({
  repoPath,
  base,
  head,
}: {
  repoPath: string;
  base?: string;
  head?: string;
}) {
  const [plan, setPlan] = useState<Selection>();
  return (
    <>
      <Heading
        title="Intelligent test optimizer"
        description="Prioritize regression tests within an estimated serial execution budget."
      />
      <div className="stack">
        <section className="panel">
          <h2 className="flex items-center gap-2">
            <Timer size={18} /> Test budget
          </h2>
          <Form
            label="Generate recommendations"
            action={async (values) => {
              setPlan(undefined);
              const list = (key: string) =>
                String(values.get(key) ?? "")
                  .split(/[\n,]+/)
                  .map((v) => v.trim())
                  .filter(Boolean);
              setPlan(
                await api<Selection>(
                  repoPath + "/test-recommendations",
                  "POST",
                  {
                    base_sha: values.get("base_sha"),
                    head_sha: values.get("head_sha"),
                    budget_ms: Number(values.get("seconds")) * 1000,
                    mandatory_test_ids: list("mandatory"),
                    critical_modules: list("critical"),
                  },
                ),
              );
            }}
          >
            <Range repoPath={repoPath} base={base} head={head} />
            <label>
              Execution budget in seconds
              <input
                name="seconds"
                type="number"
                min={1}
                max={86400}
                defaultValue={60}
                required
              />
            </label>
            <label>
              Mandatory test IDs (optional)
              <textarea
                name="mandatory"
                placeholder="One selected or omitted test ID per line"
              />
            </label>
            <label>
              Critical Python modules (optional)
              <input name="critical" placeholder="payments.core, app.models" />
            </label>
          </Form>
        </section>
        {plan && (
          <>
            <section className="panel">
              <h2>
                Recommendation <Badge value={plan.status} />
              </h2>
              <p>
                {human(plan.method)} · {plan.selected.length} selected ·{" "}
                {plan.omitted_count} omitted
              </p>
              <dl className="metric-strip">
                <div>
                  <dt>Estimated selected</dt>
                  <dd>{(plan.estimated_selected_ms / 1000).toFixed(2)} s</dd>
                </div>
                <div>
                  <dt>Budget</dt>
                  <dd>{plan.budget_ms / 1000} s</dd>
                </div>
                <div>
                  <dt>Estimated suite</dt>
                  <dd>{(plan.estimated_suite_ms / 1000).toFixed(2)} s</dd>
                </div>
              </dl>
              {plan.status === "mandatory_budget_infeasible" && (
                <p>
                  Mandatory tests require at least{" "}
                  {plan.mandatory_required_ms / 1000} seconds.
                </p>
              )}
              {plan.uncertainty.length > 0 && (
                <p>
                  Evidence limitations ·{" "}
                  {plan.uncertainty.map(human).join(", ")}
                </p>
              )}
              {plan.estimated_wider_budget_ms !== null && (
                <p>
                  Estimated wider testing budget ·{" "}
                  {plan.estimated_wider_budget_ms / 1000} s
                </p>
              )}
            </section>
            <DataTable
              rows={plan.selected.map((r, index) => ({
                ...r,
                id: r.test_id,
                rank: index + 1,
              }))}
              caption="Selected tests"
              empty="No tests fit the current plan"
              search={(r) =>
                `${r.name} ${r.test_id} ${r.affected_modules.join(" ")}`
              }
              columns={[
                { title: "Rank", render: (r) => r.rank, sort: (r) => r.rank },
                {
                  title: "Test",
                  render: (r) => (
                    <>
                      <strong>{r.name}</strong>
                      <br />
                      <code>{r.test_id}</code>
                    </>
                  ),
                  sort: (r) => r.name,
                },
                {
                  title: "Estimated runtime",
                  render: (r) => `${r.features.estimated_duration_ms} ms`,
                  sort: (r) => r.features.estimated_duration_ms,
                },
                {
                  title: "Evidence",
                  render: (r) => (
                    <div className="flex flex-wrap gap-1">
                      {r.mandatory && <Badge value="mandatory" />}
                      {r.features.observed_flaky && (
                        <Badge value="observed flaky" />
                      )}
                      {r.affected_modules.length > 0 && (
                        <small>{r.affected_modules.join(", ")}</small>
                      )}
                    </div>
                  ),
                },
                {
                  title: "Failure probability",
                  render: (r) => pct(r.failure_probability),
                },
              ]}
            />
            {plan.unselected.length > 0 && (
              <details className="panel">
                <summary>Omitted tests</summary>
                <ul>
                  {plan.unselected.map((test) => (
                    <li key={test.test_id}>
                      {test.name} · <code>{test.test_id}</code>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </>
        )}
      </div>
    </>
  );
}

type SavedPrediction = {
  id: string;
  commit_sha: string;
  model_version_id: string;
  risk_score: number;
  created_at: string;
};
type SavedExplanation = {
  id: string;
  method: string;
  result: Risk["explanation"];
};

export function Explainability({
  repoPath,
  prefix,
  selected,
  link,
}: {
  repoPath: string;
  prefix: string;
  selected: string | null;
  link: (path: string, values?: Record<string, string>) => string;
}) {
  const pagination = useCursor(repoPath + "/predictions");
  const results = useResource<Page<SavedPrediction>>(pagination.url);
  const saved = useResource<SavedPrediction>(
    selected ? repoPath + "/predictions/" + selected : null,
  );
  const prediction =
    saved.data ?? results.data?.items.find((row) => row.id === selected);
  const explanation = useResource<SavedExplanation[]>(
    selected ? repoPath + "/predictions/" + selected + "/explanations" : null,
  );
  const model = useResource<{ version: string }>(
    prediction ? prefix + "/models/" + prediction.model_version_id : null,
  );
  const result = explanation.data?.[0]?.result;
  const values =
    result?.factors
      .map((f) => ({ ...f, label: human(f.feature) }))
      .slice(0, 10) ?? [];
  return (
    <>
      <Heading
        title="Explainable AI"
        description="Understand what moved an actual CI prediction and inspect the historical inputs."
        action={
          <Button asChild variant="outline">
            <a href={link("/risk")}>
              <GitCompare size={16} />
              Score a commit
            </a>
          </Button>
        }
      />
      <div className="stack">
        {results.loading ? (
          <Skeleton />
        ) : results.error ? (
          <Notice text={results.error} retry={results.reload} />
        ) : (
          <DataTable
            rows={results.data?.items ?? []}
            caption="Saved predictions"
            empty="No predictions have been saved"
            search={(r) => r.commit_sha}
            cursor={results.data?.next_cursor}
            next={() =>
              results.data?.next_cursor &&
              pagination.next(results.data.next_cursor)
            }
            previous={pagination.previous}
            columns={[
              {
                title: "Commit",
                render: (r) => <code>{r.commit_sha.slice(0, 12)}</code>,
                sort: (r) => r.commit_sha,
              },
              {
                title: "CI failure risk",
                render: (r) => pct(r.risk_score),
                sort: (r) => r.risk_score,
              },
              {
                title: "Saved",
                render: (r) => date(r.created_at),
                sort: (r) => r.created_at,
              },
              {
                title: "Explanation",
                render: (r) => (
                  <a href={link("/explainability", { prediction: r.id })}>
                    Inspect factors <ArrowRight className="inline" size={13} />
                  </a>
                ),
              },
            ]}
          />
        )}
        {explanation.loading ? (
          <Skeleton />
        ) : explanation.error ? (
          <Notice text={explanation.error} retry={explanation.reload} />
        ) : selected && !result ? (
          <Empty title="No explanation was saved for this prediction" />
        ) : (
          result && (
            <section className="panel">
              <h2>Model attributions</h2>
              <p>
                {human(result.method)} · {human(result.scale)}
                {prediction &&
                  ` · ${pct(prediction.risk_score)} failure probability`}
                {model.data && ` · ${model.data.version}`}
              </p>
              <p>
                Feature importance shows model associations. It cannot establish
                causation.
              </p>
              {values.length ? (
                <div
                  className="chart"
                  role="region"
                  aria-label="Signed feature attributions"
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={values} accessibilityLayer>
                      <CartesianGrid stroke="var(--border)" vertical={false} />
                      <XAxis dataKey="label" />
                      <YAxis width={45} />
                      <Tooltip
                        contentStyle={{
                          background: "var(--card)",
                          color: "var(--foreground)",
                          border: "1px solid var(--border)",
                        }}
                      />
                      <Bar dataKey="contribution" isAnimationActive={false}>
                        {values.map((f) => (
                          <Cell
                            key={f.feature}
                            fill={
                              f.contribution < 0
                                ? "var(--accent)"
                                : "var(--danger-ink)"
                            }
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <Empty title="No nonzero attributions" />
              )}
              <DataTable
                caption="Feature evidence"
                empty="No contributing features"
                rows={result.factors.map((f) => ({ ...f, id: f.feature }))}
                columns={[
                  {
                    title: "Feature",
                    render: (r) => human(r.feature),
                    sort: (r) => r.feature,
                  },
                  {
                    title: "Input",
                    render: (r) =>
                      r.value === null ? "Missing" : String(r.value),
                  },
                  {
                    title: "Contribution",
                    render: (r) => r.contribution.toFixed(4),
                    sort: (r) => r.contribution,
                  },
                ]}
              />
              <h3>Historical evidence</h3>
              <p>
                {result.history.failure_count} failures in{" "}
                {result.history.build_count} verified CI attempts.
              </p>
              <h3>Uncertainty and actions</h3>
              <ul>
                {result.uncertainty.warnings.map((warning) => (
                  <li key={warning}>{human(warning)}</li>
                ))}
                {result.recommended_actions.map((action) => (
                  <li key={action}>{action}</li>
                ))}
              </ul>
            </section>
          )
        )}
      </div>
    </>
  );
}
