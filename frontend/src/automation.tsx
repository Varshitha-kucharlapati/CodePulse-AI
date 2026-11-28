import { Button } from "./components/ui/button";
import { Heading } from "./pages";
import {
  Badge,
  date,
  Empty,
  human,
  Notice,
  pct,
  Skeleton,
  useResource,
} from "./ui";

type Report = {
  id: string;
  event: string;
  head_sha: string;
  status: string;
  created_at: string;
  pull_number: number | null;
  error_code: string | null;
  publication: { check_id?: number; comment_id?: number };
  result: {
    limitations: string[];
    source: {
      summary: {
        changed_files: number;
        added_lines: number;
        deleted_lines: number;
      } | null;
    } | null;
    dependency_impact: {
      head: { changed: string[]; affected: { module: string }[] };
    } | null;
    test_recommendations: {
      budget_ms: number;
      estimated_selected_ms: number;
      selected: { test_id: string; name: string }[];
      wider_testing_recommended: boolean;
    } | null;
    prediction:
      | {
          status: "ok";
          prediction_id: string;
          model_version: string;
          failure_probability: number;
          explanation: {
            factors: {
              feature: string;
              value: number | string | null;
              contribution: number;
            }[];
            history: { build_count: number; failure_count: number };
            uncertainty: { warnings: string[] };
            recommended_actions: string[];
          };
        }
      | { status: "unavailable" | "insufficient_data"; reason: string };
  } | null;
};

type Link = (path: string, values?: Record<string, string>) => string;

export function Automation({
  repoPath,
  selected,
  link,
}: {
  repoPath: string;
  selected: string | null;
  link: Link;
}) {
  const endpoint = repoPath + "/github-automation";
  const recent = useResource<Omit<Report, "result">[]>(
    selected ? null : endpoint,
  );
  const detail = useResource<Report>(
    selected ? endpoint + "/" + encodeURIComponent(selected) : null,
  );
  const report = detail.data;
  const result = report?.result;
  const impact = result?.dependency_impact?.head;
  const tests = result?.test_recommendations;
  const risk = result?.prediction;
  return (
    <>
      <Heading
        title="GitHub automation"
        description="Advisory analysis for signed GitHub push and pull request events."
        action={
          <Button
            variant="outline"
            onClick={selected ? detail.reload : recent.reload}
          >
            Refresh
          </Button>
        }
      />
      {selected && (
        <a
          className="text-primary underline underline-offset-4"
          href={link("/automation")}
        >
          All deliveries
        </a>
      )}
      {(recent.loading || detail.loading) && <Skeleton />}
      {recent.error && <Notice text={recent.error} retry={recent.reload} />}
      {detail.error && <Notice text={detail.error} retry={detail.reload} />}
      {recent.data && (
        <section className="panel">
          {recent.data.length === 0 ? (
            <Empty title="No GitHub deliveries for this repository" />
          ) : (
            <ul className="grid gap-3">
              {recent.data.map((row) => (
                <li key={row.id} className="flex flex-wrap items-center gap-3">
                  <a
                    className="text-primary underline underline-offset-4"
                    href={link("/automation", { delivery: row.id })}
                  >
                    {row.pull_number
                      ? `Pull request #${row.pull_number}`
                      : "Push"}{" "}
                    · {row.head_sha.slice(0, 12)}
                  </a>
                  <Badge value={row.status} />
                  <time dateTime={row.created_at}>{date(row.created_at)}</time>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      {report && (
        <section className="panel stack">
          <div className="flex flex-wrap items-center gap-3">
            <h2>
              {report.pull_number
                ? `Pull request #${report.pull_number}`
                : "Push analysis"}
            </h2>
            <Badge value={report.status} />
          </div>
          <p>
            <code className="break-all">{report.head_sha}</code> ·{" "}
            {date(report.created_at)}
          </p>
          {report.error_code && <Notice text={human(report.error_code)} />}
          {report.publication.check_id && (
            <p>GitHub check run #{report.publication.check_id}</p>
          )}
          {report.publication.comment_id && (
            <p>Pull request comment #{report.publication.comment_id}</p>
          )}
          {!result && report.status !== "failed" && (
            <p>Analysis is pending. Refresh for updates.</p>
          )}
          {result?.limitations.map((item) => (
            <Notice key={item} text={human(item)} />
          ))}
          {result?.source?.summary && (
            <p>
              {result.source.summary.changed_files} changed files · +
              {result.source.summary.added_lines} / −
              {result.source.summary.deleted_lines} lines
            </p>
          )}
          {impact && (
            <div>
              <h3>Static dependency impact</h3>
              <p>
                Changed modules:{" "}
                {impact.changed.join(", ") || "None identified"}
              </p>
              <p>
                Affected modules:{" "}
                {impact.affected.map((row) => row.module).join(", ") ||
                  "None identified"}
              </p>
            </div>
          )}
          {tests && (
            <div>
              <h3>Recommended tests</h3>
              <p>
                Estimated {tests.estimated_selected_ms} ms of {tests.budget_ms}{" "}
                ms.
              </p>
              {tests.wider_testing_recommended && (
                <p>Wider testing recommended.</p>
              )}
              <ul className="list-inside list-disc">
                {tests.selected.map((test) => (
                  <li key={test.test_id}>{test.name}</li>
                ))}
              </ul>
              {tests.selected.length === 0 && <p>No tests selected.</p>}
            </div>
          )}
          {risk && (
            <div className="grid gap-2">
              <h3>CI failure prediction</h3>
              {risk.status === "ok" ? (
                <>
                  <p>
                    {pct(risk.failure_probability)} · Model {risk.model_version}
                  </p>
                  <p>
                    {risk.explanation.history.failure_count} failures across{" "}
                    {risk.explanation.history.build_count} verified prior
                    attempts.
                  </p>
                  <p>
                    Feature contributions describe model associations. They do
                    not establish causation.
                  </p>
                  <ul className="list-inside list-disc">
                    {risk.explanation.factors.map((item) => (
                      <li key={item.feature}>
                        {human(item.feature)} ({item.value ?? "missing"}){" "}
                        {item.contribution > 0 ? "increases" : "decreases"}{" "}
                        modeled risk.
                      </li>
                    ))}
                  </ul>
                  <p>
                    {risk.explanation.uncertainty.warnings
                      .map(human)
                      .join(", ")}
                  </p>
                  {risk.explanation.recommended_actions.map((action) => (
                    <p key={action}>{action}</p>
                  ))}
                </>
              ) : (
                <p>{human(risk.reason)}</p>
              )}
            </div>
          )}
        </section>
      )}
    </>
  );
}
