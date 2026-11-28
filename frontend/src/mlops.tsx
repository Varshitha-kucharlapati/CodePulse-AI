import { useId, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "./auth";
import { Button } from "./components/ui/button";
import {
  Badge,
  Confirm,
  date,
  Empty,
  human,
  Notice,
  pct,
  Skeleton,
  useResource,
} from "./ui";

export type RegistryModel = {
  id: string;
  model_name: string;
  version: string;
  artifact_digest: string | null;
  registry_info: {
    run_id: string;
    registered_version: string;
    dataset_manifest_sha256: string;
    feature_schema_version: string;
    validation: { eligible: boolean; rules: Record<string, boolean> };
  } | null;
};

type Deployment = {
  model_version_id: string | null;
  generation: number;
  action: "promote" | "rollback";
  reason: string;
  created_at: string;
};

type Monitoring = {
  model_version: string | null;
  schema_version: string | null;
  as_of: string;
  capped: boolean;
  prediction_statistics: {
    count: number;
    mean_probability: number | null;
    distribution: number[];
    latency_samples: number;
    latency_p50_ms: number | null;
    latency_p95_ms: number | null;
  };
  feature_drift: {
    feature: string;
    psi: number | null;
    sample_count: number;
    status: string;
  }[];
  verified_performance: {
    status: string;
    verified_outcomes: number;
    awaiting_or_unmatched: number;
    metrics: {
      precision: number;
      recall: number;
      f1: number;
      pr_auc_ap: number | null;
      roc_auc: number | null;
      brier: number;
      ece: number;
    } | null;
  };
};

function number(value: number | null | undefined, decimals = 3) {
  return value == null ? "Unavailable" : value.toFixed(decimals);
}

export function MLMonitoring({
  prefix,
  models,
  admin,
  onDeployment,
}: {
  prefix: string;
  models: RegistryModel[];
  admin: boolean;
  onDeployment: () => void;
}) {
  const formId = useId();
  const [days, setDays] = useState("30");
  const [version, setVersion] = useState("");
  const [action, setAction] = useState<Deployment["action"]>("promote");
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState(false);
  const deployments = useResource<Deployment[]>(prefix + "/mlops/deployments");
  const query = new URLSearchParams({ days });
  if (version) query.set("model_id", version);
  const monitor = useResource<Monitoring>(
    prefix + "/mlops/monitoring?" + query.toString(),
  );
  const stats = monitor.data?.prediction_statistics;
  const verified = monitor.data?.verified_performance;
  const measured = verified?.metrics;
  const currentTarget = deployments.data?.[0]?.model_version_id ?? null;
  const selectable = models.filter(
    (model) =>
      model.id !== currentTarget &&
      (action === "promote"
        ? model.registry_info?.validation.eligible
        : deployments.data?.some(
            (row) =>
              row.action === "promote" && row.model_version_id === model.id,
          )),
  );
  const modelName = (id: string | null) =>
    id
      ? (models.find((model) => model.id === id)?.version ?? id)
      : "Default model";

  return (
    <>
      <section className="panel stack">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2>Production monitoring</h2>
          <Button variant="outline" onClick={monitor.reload}>
            Refresh monitoring
          </Button>
        </div>
        <div className="flex flex-wrap gap-4">
          <label className="grid gap-1">
            Model version
            <select
              value={version}
              onChange={(event) => setVersion(event.target.value)}
            >
              <option value="">Most recently scored</option>
              {models.map((model) => (
                <option value={model.id} key={model.id}>
                  {model.version}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1">
            Observation window
            <select
              value={days}
              onChange={(event) => setDays(event.target.value)}
            >
              {[7, 30, 90].map((value) => (
                <option value={value} key={value}>
                  {value} days
                </option>
              ))}
            </select>
          </label>
        </div>
        {monitor.loading && <Skeleton />}
        {monitor.error && (
          <Notice retry={monitor.reload} text={monitor.error} />
        )}
        {monitor.data && (
          <>
            <p>
              {monitor.data.model_version ?? "No tracked model"} ·{" "}
              {monitor.data.schema_version ?? "No feature schema recorded"} ·{" "}
              {date(monitor.data.as_of)}
            </p>
            {monitor.data.capped && (
              <Notice text="The dashboard uses the most recent 5,000 predictions in this window." />
            )}
            <div className="grid-pair">
              <section className="stack">
                <h3>Prediction statistics · no outcomes required</h3>
                <p>
                  {stats?.count ?? 0} scored requests · mean predicted
                  probability {pct(stats?.mean_probability)}
                </p>
                <p>
                  Inference latency from {stats?.latency_samples ?? 0} samples ·
                  p50 {number(stats?.latency_p50_ms, 2)} ms · p95{" "}
                  {number(stats?.latency_p95_ms, 2)} ms
                </p>
                {stats?.count ? (
                  <div
                    className="chart"
                    role="region"
                    aria-label="Predicted probability distribution"
                  >
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={stats.distribution.map((count, bin) => ({
                          count,
                          bin: `${bin * 10}–${(bin + 1) * 10}%`,
                        }))}
                        accessibilityLayer
                      >
                        <CartesianGrid
                          stroke="var(--border)"
                          vertical={false}
                        />
                        <XAxis dataKey="bin" />
                        <YAxis allowDecimals={false} width={40} />
                        <Tooltip />
                        <Bar
                          dataKey="count"
                          name="Predictions"
                          fill="var(--accent)"
                          isAnimationActive={false}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                ) : (
                  <Empty title="No predictions in this window" />
                )}
              </section>
              <section className="stack">
                <h3>Performance on verified outcomes</h3>
                <p>
                  {verified?.verified_outcomes ?? 0} verified ·{" "}
                  {verified?.awaiting_or_unmatched ?? 0} awaiting or unmatched
                </p>
                {!measured ? (
                  <Empty title="Measured performance is unavailable" />
                ) : (
                  <>
                    {verified?.status === "single_outcome_class" && (
                      <Notice text="Only one outcome class has been observed. Classification and calibration results have limited evidence." />
                    )}
                    <dl className="grid grid-cols-2 gap-3">
                      {Object.entries({
                        Precision: pct(measured.precision),
                        Recall: pct(measured.recall),
                        F1: number(measured.f1),
                        "PR-AUC": number(measured.pr_auc_ap),
                        "ROC-AUC": number(measured.roc_auc),
                        Brier: number(measured.brier),
                        "Calibration error": number(measured.ece),
                      }).map(([key, value]) => (
                        <div key={key}>
                          <dt>{key}</dt>
                          <dd>
                            <strong>{value}</strong>
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </>
                )}
              </section>
            </div>
            <section className="stack">
              <h3>Input feature drift</h3>
              <p>
                Population stability index compares observed inputs with the
                selected model’s training distribution.
              </p>
              <ul className="plain-list activity-list">
                {monitor.data.feature_drift.map((item) => (
                  <li key={item.feature}>
                    <span>{human(item.feature)}</span>
                    <strong>
                      {item.psi !== null ? `PSI ${item.psi.toFixed(3)} · ` : ""}
                      {human(item.status)} · {item.sample_count} comparable
                      samples
                    </strong>
                  </li>
                ))}
              </ul>
            </section>
          </>
        )}
      </section>
      <section className="panel stack">
        <h2>Deployment approvals</h2>
        {deployments.loading && <Skeleton />}
        {deployments.error && (
          <Notice text={deployments.error} retry={deployments.reload} />
        )}
        {deployments.data && (
          <>
            {!deployments.data.length ? (
              <Empty title="No deployment approvals recorded" />
            ) : (
              <ul className="plain-list activity-list">
                {deployments.data.map((row) => (
                  <li key={row.generation}>
                    <span>
                      <Badge value={row.action} />{" "}
                      {modelName(row.model_version_id)} · {date(row.created_at)}
                    </span>
                    <span>{row.reason}</span>
                  </li>
                ))}
              </ul>
            )}
            {admin && (
              <form
                className="stack"
                onSubmit={(event) => {
                  event.preventDefault();
                  setConfirm(true);
                }}
              >
                <div className="flex flex-wrap gap-4">
                  <label className="grid gap-1">
                    Deployment action
                    <select
                      value={action}
                      onChange={(event) => {
                        setAction(
                          event.target.value === "rollback"
                            ? "rollback"
                            : "promote",
                        );
                        setTarget("");
                      }}
                    >
                      <option value="promote">
                        Promote validated candidate
                      </option>
                      <option value="rollback">Roll back</option>
                    </select>
                  </label>
                  <label className="grid gap-1">
                    Target model
                    <select
                      value={target}
                      required={action === "promote"}
                      onChange={(event) => setTarget(event.target.value)}
                    >
                      <option value="">
                        {action === "promote"
                          ? "Select approved-for-promotion candidate"
                          : "Default model"}
                      </option>
                      {selectable.map((item) => (
                        <option value={item.id} key={item.id}>
                          {item.version}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="grid gap-1" htmlFor={formId}>
                  Approval reason
                  <input
                    id={formId}
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                    required
                    minLength={10}
                    maxLength={500}
                  />
                </label>
                <div>
                  <Button
                    disabled={
                      (action === "promote" && !target) ||
                      (target || null) === currentTarget
                    }
                  >
                    Review deployment change
                  </Button>
                </div>
              </form>
            )}
          </>
        )}
      </section>
      <Confirm
        title={
          action === "promote"
            ? "Promote this model?"
            : "Roll back the deployed model?"
        }
        description={`This changes the CI model used by this organization. Target model ${modelName(target || null)}.`}
        open={confirm}
        onOpenChange={setConfirm}
        actionLabel="Approve change"
        destructive={false}
        onConfirm={async () => {
          await api(prefix + "/mlops/deployments/" + action, "POST", {
            model_version_id: target || null,
            expected_generation: deployments.data?.[0]?.generation ?? 0,
            reason,
          });
          setReason("");
          setTarget("");
          deployments.reload();
          monitor.reload();
          onDeployment();
        }}
      />
    </>
  );
}
