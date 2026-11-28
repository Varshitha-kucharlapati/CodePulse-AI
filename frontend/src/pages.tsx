import {
  Activity,
  ArrowRight,
  Bell,
  Box,
  GitCommitHorizontal,
  Plus,
  Terminal,
  Workflow,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "./auth";
import type { Organization } from "./account";
import { Button } from "./components/ui/button";
import {
  ConnectGitHub,
  GitHubRepository,
  type ConnectedRepository,
} from "./github";
import { MLMonitoring, type RegistryModel } from "./mlops";
import {
  Badge,
  Confirm,
  DataTable,
  Empty,
  Notice,
  Skeleton,
  date,
  human,
  message,
  pct,
  useCursor,
  useResource,
  type Page,
} from "./ui";

export type Scope = (path: string, org?: string, repo?: string) => string;
export type Commit = {
  id: string;
  sha: string;
  message: string;
  author_name: string | null;
  committed_at: string;
};
export type Build = {
  id: string;
  commit_sha: string | null;
  external_run_id: string;
  attempt: number;
  status: string;
  conclusion: string | null;
  started_at: string | null;
  finished_at: string | null;
  test_import_state: string | null;
};
type Pull = {
  id: string;
  number: number;
  title: string;
  state: string;
  base_ref: string;
  head_ref: string;
  base_commit_sha: string | null;
  head_commit_sha: string | null;
  opened_at: string;
  github_updated_at: string | null;
};
type Patch = {
  path: string;
  kind: string;
  additions: number;
  deletions: number;
  patch: string | null;
  patch_state: string;
};
type PullDetail = Pull & {
  github_files: {
    state: string;
    base_sha: string;
    head_sha: string;
    files: Patch[] | null;
  } | null;
};
type RunJob = {
  id: string;
  status: string;
  error_code: string | null;
  result?: {
    model_version?: string;
    evaluation?: { test?: Record<string, number | null> };
  };
};

export function Heading({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="page-heading">
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {action}
    </div>
  );
}

function Metrics({
  items,
}: {
  items: {
    label: string;
    value: React.ReactNode;
    icon?: typeof Activity;
    description?: string;
  }[];
}) {
  return (
    <div className="stat-grid">
      {items.map(({ label, value, icon: Icon, description }) => (
        <div className="panel stat-card" key={label}>
          {Icon && <Icon size={17} />}
          <small>{label}</small>
          <strong>{value}</strong>
          {description && <small>{description}</small>}
        </div>
      ))}
    </div>
  );
}

const tooltip = {
  background: "var(--card)",
  color: "var(--foreground)",
  border: "1px solid var(--border)",
  borderRadius: 8,
};

export function BuildChart({ builds }: { builds: Build[] }) {
  const buckets = new Map<
    string,
    { name: string; Passed: number; Failed: number; Other: number }
  >();
  for (const build of builds) {
    const key = (build.started_at ?? build.finished_at)?.slice(0, 10);
    if (!key) continue;
    const group = buckets.get(key) ?? {
      name: key,
      Passed: 0,
      Failed: 0,
      Other: 0,
    };
    if (build.conclusion === "success") group.Passed++;
    else if (build.conclusion === "failure") group.Failed++;
    else group.Other++;
    buckets.set(key, group);
  }
  const chart = Array.from(buckets.values()).sort((a, b) =>
    a.name.localeCompare(b.name),
  );
  if (!chart.length)
    return (
      <Empty title="No dated build activity">
        Sync a connected repository to import workflow attempts.
      </Empty>
    );
  return (
    <div
      className="chart"
      role="region"
      aria-label="Imported build outcomes by date"
    >
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={chart} accessibilityLayer>
          <CartesianGrid stroke="var(--border)" vertical={false} />
          <XAxis dataKey="name" />
          <YAxis allowDecimals={false} width={35} />
          <Tooltip contentStyle={tooltip} cursor={{ fill: "var(--muted)" }} />
          <Legend />
          <Bar
            dataKey="Passed"
            stackId="outcomes"
            fill="var(--accent)"
            isAnimationActive={false}
          />
          <Bar
            dataKey="Failed"
            stackId="outcomes"
            fill="var(--danger-ink)"
            isAnimationActive={false}
          />
          <Bar
            dataKey="Other"
            stackId="outcomes"
            fill="var(--warn-ink)"
            isAnimationActive={false}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function Dashboard({
  organization,
  repositories,
  repository,
  repoPath,
  scope,
}: {
  organization?: Organization;
  repositories: ConnectedRepository[];
  repository?: ConnectedRepository;
  repoPath: string | null;
  scope: Scope;
}) {
  const builds = useResource<Page<Build>>(
    repoPath ? repoPath + "/builds?limit=100" : null,
  );
  const commits = useResource<Page<Commit>>(
    repoPath ? repoPath + "/commits?limit=25" : null,
  );
  const notices = useResource<Page<{ id: string; read_at: string | null }>>(
    organization
      ? `/organizations/${organization.id}/notifications?limit=100`
      : null,
  );
  const rows = builds.data?.items ?? [];
  return (
    <>
      <Heading
        title="Developer dashboard"
        description={
          organization
            ? `Engineering activity for ${organization.name}.`
            : "Create a workspace to bring in repository and CI activity."
        }
        action={
          <Button asChild>
            <a href={scope(organization ? "/onboarding" : "/organizations")}>
              <Plus size={16} />
              {organization ? "Connect repository" : "Create organization"}
            </a>
          </Button>
        }
      />
      {organization ? (
        <div className="stack">
          <Metrics
            items={[
              {
                label: "Loaded repositories",
                value: repositories.length,
                icon: Box,
              },
              {
                label: "Builds in fetched page",
                value: builds.data ? rows.length : "—",
                icon: Workflow,
                description: builds.data?.next_cursor
                  ? "Additional build pages available"
                  : undefined,
              },
              {
                label: "Failed in fetched page",
                value: builds.data
                  ? rows.filter((build) => build.conclusion === "failure")
                      .length
                  : "—",
                icon: Activity,
              },
              {
                label: "Unread in fetched page",
                value: notices.data
                  ? notices.data.items.filter((n) => !n.read_at).length
                  : "—",
                icon: Bell,
              },
            ]}
          />
          <div className="grid-pair">
            <section className="panel">
              <h2>Build activity</h2>
              <p>
                {repository
                  ? `${repository.owner}/${repository.name} · fetched build page`
                  : "Select a repository."}
              </p>
              {builds.loading ? (
                <Skeleton />
              ) : builds.error ? (
                <Notice text={builds.error} retry={builds.reload} />
              ) : (
                <BuildChart builds={rows} />
              )}
            </section>
            <section className="panel">
              <h2>Imported commits</h2>
              <p>Latest timestamps within the fetched commit page.</p>
              {commits.loading ? (
                <Skeleton />
              ) : commits.error ? (
                <Notice text={commits.error} retry={commits.reload} />
              ) : commits.data?.items.length ? (
                <ul className="plain-list activity-list">
                  {[...commits.data.items]
                    .sort((a, b) =>
                      b.committed_at.localeCompare(a.committed_at),
                    )
                    .slice(0, 5)
                    .map((commit) => (
                      <li key={commit.id}>
                        <GitCommitHorizontal size={17} />
                        <div>
                          <strong>{commit.message.split("\n")[0]}</strong>
                          <small>{date(commit.committed_at)}</small>
                        </div>
                        <code>{commit.sha.slice(0, 7)}</code>
                      </li>
                    ))}
                </ul>
              ) : (
                <Empty title="No imported commits" />
              )}
              <Button asChild variant="outline">
                <a href={scope("/commits")}>
                  Open commit history <ArrowRight size={15} />
                </a>
              </Button>
            </section>
          </div>
        </div>
      ) : (
        <div className="panel">
          <Empty title="Your workspace is ready to set up">
            <Button asChild>
              <a href="/organizations">Create an organization</a>
            </Button>
          </Empty>
        </div>
      )}
    </>
  );
}

export function Onboarding({
  organization,
  scope,
  connected,
}: {
  organization?: Organization;
  scope: Scope;
  connected: (repo: ConnectedRepository) => void;
}) {
  return (
    <>
      <Heading
        title="Connect a repository"
        description="Import commits, pull requests and workflow evidence from GitHub."
      />
      <div className="grid-pair">
        <section className="panel">
          <h2>GitHub connection</h2>
          {!organization ? (
            <Empty title="An organization is required">
              <Button asChild>
                <a href="/organizations">Create organization</a>
              </Button>
            </Empty>
          ) : organization.role !== "administrator" ? (
            <Empty title="Administrator access required">
              Ask an organization administrator to connect the repository.
            </Empty>
          ) : (
            <ConnectGitHub
              prefix={`/organizations/${organization.id}`}
              connected={connected}
            />
          )}
        </section>
        <section className="panel">
          <h2>After you connect</h2>
          <ol className="checklist">
            <li>Open the repository overview.</li>
            <li>Queue a GitHub synchronization to import evidence.</li>
            <li>Review any import gaps before using release or risk tools.</li>
          </ol>
          <a href={scope("/repositories")}>
            Go to repository overview{" "}
            <ArrowRight className="inline" size={14} />
          </a>
        </section>
      </div>
    </>
  );
}

export function Overview({
  repo,
  prefix,
  canSync,
  scope,
  link,
}: {
  repo: ConnectedRepository;
  prefix: string;
  canSync: boolean;
  scope: Scope;
  link: (path: string, values?: Record<string, string>) => string;
}) {
  const repoPath = `${prefix}/repositories/${repo.id}`;
  const cursor = useCursor(repoPath + "/builds");
  const resource = useResource<Page<Build>>(cursor.url);
  const [filter, setFilter] = useState("all");
  const rows = resource.data?.items ?? [];
  return (
    <>
      <Heading
        title={`${repo.owner}/${repo.name}`}
        description="Repository metadata, synchronization status and imported CI history."
        action={
          <Button asChild variant="outline">
            <a href={scope("/onboarding")}>
              <Plus size={16} /> Connect another
            </a>
          </Button>
        }
      />
      <div className="stack">
        <div className="grid-pair">
          <section className="panel">
            <h2>Connection</h2>
            <p>
              {repo.github?.private
                ? "Private GitHub repository"
                : repo.github
                  ? "Public GitHub repository"
                  : "Repository record"}
            </p>
            <p>
              Default branch ·{" "}
              <code>{repo.default_branch ?? "Unavailable"}</code>
            </p>
            <ul className="plain-list">
              <GitHubRepository
                repository={repo}
                prefix={prefix}
                canSync={canSync}
                showTools={false}
                onSynced={resource.reload}
              />
            </ul>
          </section>
          <section className="panel">
            <h2>CI outcomes on this page</h2>
            {resource.loading ? <Skeleton /> : <BuildChart builds={rows} />}
          </section>
        </div>
        <div>
          <h2 className="mb-3">Build history</h2>
          {resource.loading ? (
            <Skeleton />
          ) : resource.error ? (
            <Notice text={resource.error} retry={resource.reload} />
          ) : (
            <DataTable
              caption="Build history"
              empty="No matching imported builds"
              rows={rows.filter(
                (row) => filter === "all" || row.conclusion === filter,
              )}
              search={(row) =>
                `${row.external_run_id} ${row.commit_sha} ${row.conclusion}`
              }
              filter={
                <select
                  aria-label="Build outcome"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                >
                  <option value="all">All outcomes</option>
                  <option value="success">Success</option>
                  <option value="failure">Failure</option>
                </select>
              }
              cursor={resource.data?.next_cursor}
              next={() =>
                resource.data?.next_cursor &&
                cursor.next(resource.data.next_cursor)
              }
              previous={cursor.previous}
              columns={[
                {
                  title: "Run",
                  render: (r) => (
                    <code>
                      {r.external_run_id} · {r.attempt}
                    </code>
                  ),
                  sort: (r) => r.external_run_id,
                },
                {
                  title: "Outcome",
                  render: (r) => <Badge value={r.conclusion ?? r.status} />,
                  sort: (r) => r.conclusion ?? r.status,
                },
                {
                  title: "Commit",
                  render: (r) =>
                    r.commit_sha ? (
                      <a href={link("/risk", { sha: r.commit_sha })}>
                        <code>{r.commit_sha.slice(0, 9)}</code>
                      </a>
                    ) : (
                      "Unavailable"
                    ),
                },
                {
                  title: "Diagnosis",
                  render: (r) =>
                    canSync && r.conclusion === "failure" && r.commit_sha ? (
                      <a
                        href={link("/diagnosis", {
                          sha: r.commit_sha,
                          build: r.id,
                        })}
                      >
                        Investigate
                      </a>
                    ) : (
                      "—"
                    ),
                },
                {
                  title: "Started",
                  render: (r) => date(r.started_at),
                  sort: (r) => r.started_at ?? "",
                },
                {
                  title: "Test evidence",
                  render: (r) =>
                    r.test_import_state ? (
                      <Badge value={r.test_import_state} />
                    ) : (
                      "Unavailable"
                    ),
                },
              ]}
            />
          )}
        </div>
      </div>
    </>
  );
}

export function Commits({
  repoPath,
  link,
}: {
  repoPath: string;
  link: (path: string, values?: Record<string, string>) => string;
}) {
  const cursor = useCursor(repoPath + "/commits");
  const resource = useResource<Page<Commit>>(cursor.url);
  return (
    <>
      <Heading
        title="Commit history"
        description="Search imported commit messages, authors and SHAs on the current page."
      />
      {resource.loading ? (
        <Skeleton />
      ) : resource.error ? (
        <Notice text={resource.error} retry={resource.reload} />
      ) : (
        <DataTable
          rows={resource.data?.items ?? []}
          caption="Commit history"
          empty="No commits imported"
          search={(r) => `${r.sha} ${r.message} ${r.author_name ?? ""}`}
          cursor={resource.data?.next_cursor}
          next={() =>
            resource.data?.next_cursor && cursor.next(resource.data.next_cursor)
          }
          previous={cursor.previous}
          columns={[
            {
              title: "Commit",
              render: (r) => <code title={r.sha}>{r.sha.slice(0, 10)}</code>,
              sort: (r) => r.sha,
            },
            {
              title: "Message",
              render: (r) => r.message.split("\n")[0],
              sort: (r) => r.message,
            },
            {
              title: "Author",
              render: (r) => r.author_name ?? "Unavailable",
              sort: (r) => r.author_name ?? "",
            },
            {
              title: "Committed",
              render: (r) => date(r.committed_at),
              sort: (r) => r.committed_at,
            },
            {
              title: "Analysis",
              render: (r) => (
                <a href={link("/source", { head: r.sha })}>Inspect change</a>
              ),
            },
          ]}
        />
      )}
    </>
  );
}

export function PullRequests({
  repoPath,
  selected,
  link,
}: {
  repoPath: string;
  selected: string | null;
  link: (path: string, values?: Record<string, string>) => string;
}) {
  const cursor = useCursor(repoPath + "/pull-requests");
  const resource = useResource<Page<Pull>>(cursor.url);
  const pull = useResource<PullDetail>(
    selected && /^\d+$/.test(selected)
      ? repoPath + "/pull-requests/" + selected
      : null,
  );
  const [filter, setFilter] = useState("all");
  const files = pull.data?.github_files?.files ?? [];
  const range = pull.data && {
    base: pull.data.base_commit_sha ?? pull.data.github_files?.base_sha,
    head: pull.data.head_commit_sha ?? pull.data.github_files?.head_sha,
  };
  return (
    <>
      <Heading
        title="Pull request analysis"
        description="Inspect imported branch comparisons and file patches."
      />
      <div className="stack">
        {resource.loading ? (
          <Skeleton />
        ) : resource.error ? (
          <Notice text={resource.error} retry={resource.reload} />
        ) : (
          <DataTable
            rows={(resource.data?.items ?? []).filter(
              (r) => filter === "all" || r.state === filter,
            )}
            caption="Pull requests"
            empty="No matching imported pull requests"
            search={(r) => `${r.number} ${r.title} ${r.head_ref} ${r.base_ref}`}
            cursor={resource.data?.next_cursor}
            next={() =>
              resource.data?.next_cursor &&
              cursor.next(resource.data.next_cursor)
            }
            previous={cursor.previous}
            filter={
              <select
                aria-label="Pull request state"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="all">All states</option>
                {["open", "closed", "merged"].map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            }
            columns={[
              {
                title: "Pull request",
                render: (r) => (
                  <a
                    href={link("/pull-requests", { number: String(r.number) })}
                  >
                    #{r.number} · {r.title}
                  </a>
                ),
                sort: (r) => r.number,
              },
              {
                title: "State",
                render: (r) => <Badge value={r.state} />,
                sort: (r) => r.state,
              },
              {
                title: "Branches",
                render: (r) => (
                  <code>
                    {r.head_ref} → {r.base_ref}
                  </code>
                ),
              },
              {
                title: "Updated",
                render: (r) => date(r.github_updated_at ?? r.opened_at),
                sort: (r) => r.github_updated_at ?? r.opened_at,
              },
            ]}
          />
        )}
        {pull.loading ? (
          <Skeleton />
        ) : pull.error ? (
          <Notice text={pull.error} retry={pull.reload} />
        ) : (
          pull.data && (
            <section className="panel">
              <h2>
                #{pull.data.number} · {pull.data.title}
              </h2>
              <p>
                {files.length} imported file changes ·{" "}
                {human(pull.data.github_files?.state ?? "unavailable")}
              </p>
              {range?.base && range.head && (
                <Button asChild variant="outline">
                  <a
                    href={link("/source", {
                      base: range.base,
                      head: range.head,
                    })}
                  >
                    Analyze source changes <ArrowRight size={14} />
                  </a>
                </Button>
              )}
              {files.length ? (
                files.map((file) => (
                  <details key={file.path}>
                    <summary>
                      {file.path} · +{file.additions} −{file.deletions}
                    </summary>
                    <p>
                      {human(file.kind)} · patch {human(file.patch_state)}
                    </p>
                    {file.patch && <pre className="patch">{file.patch}</pre>}
                  </details>
                ))
              ) : (
                <Empty title="File patches unavailable" />
              )}
            </section>
          )
        )}
      </div>
    </>
  );
}
type Notification = {
  id: string;
  kind: string;
  payload: { job_id?: string; kind?: string; error_code?: string };
  created_at: string;
  read_at: string | null;
};
export function Notifications({
  prefix,
  link,
}: {
  prefix: string;
  link: (path: string, values?: Record<string, string>) => string;
}) {
  const cursor = useCursor(prefix + "/notifications");
  const resource = useResource<Page<Notification>>(cursor.url);
  const [unread, setUnread] = useState(false);
  const [marking, setMarking] = useState<string>();
  const [error, setError] = useState("");
  async function mark(id: string) {
    setMarking(id);
    setError("");
    try {
      await api(prefix + "/notifications/" + id + "/read", "PUT");
      resource.reload();
    } catch (err) {
      setError(message(err));
    } finally {
      setMarking(undefined);
    }
  }
  return (
    <>
      <Heading
        title="Notifications"
        description="Review synchronization and model training outcomes for this workspace."
      />
      {error && <Notice text={error} />}
      {resource.loading ? (
        <Skeleton />
      ) : resource.error ? (
        <Notice text={resource.error} retry={resource.reload} />
      ) : (
        <DataTable
          rows={(resource.data?.items ?? []).filter(
            (row) => !unread || !row.read_at,
          )}
          caption="Notifications"
          empty="No matching notifications"
          filter={
            <label className="flex items-center gap-2">
              <input
                className="size-4"
                type="checkbox"
                checked={unread}
                onChange={(event) => setUnread(event.target.checked)}
              />
              Unread only
            </label>
          }
          cursor={resource.data?.next_cursor}
          next={() =>
            resource.data?.next_cursor && cursor.next(resource.data.next_cursor)
          }
          previous={cursor.previous}
          columns={[
            {
              title: "Notification",
              render: (r) => (
                <>
                  <Badge value={r.kind} />
                  <p>{human(r.payload.kind ?? r.kind)}</p>
                  {r.payload.error_code && (
                    <small>{human(r.payload.error_code)}</small>
                  )}
                </>
              ),
              sort: (r) => r.kind,
            },
            {
              title: "Created",
              render: (r) => date(r.created_at),
              sort: (r) => r.created_at,
            },
            {
              title: "Status",
              render: (r) => <Badge value={r.read_at ? "read" : "unread"} />,
              sort: (r) => r.read_at ?? "",
            },
            {
              title: "Actions",
              render: (r) => (
                <div className="flex flex-wrap gap-2">
                  {r.payload.job_id && (
                    <a href={link("/models", { job: r.payload.job_id })}>
                      View job
                    </a>
                  )}
                  {!r.read_at && (
                    <Button
                      variant="outline"
                      disabled={marking === r.id}
                      onClick={() => void mark(r.id)}
                    >
                      Mark as read
                    </Button>
                  )}
                </div>
              ),
            },
          ]}
        />
      )}
    </>
  );
}

type ActiveModel = {
  model_version: string;
  family: string;
  threshold: number;
  validation: {
    rows?: number;
    pr_auc_ap?: number;
    brier?: number;
    recall?: number;
    calibration?: {
      bin: number;
      mean_probability: number;
      observed_rate: number;
      count: number;
    }[];
  };
  global_importance: {
    sample_count: number;
    features: { feature: string; mean_absolute_contribution: number }[];
  } | null;
};
export function Models({
  prefix,
  initialJob,
  admin,
}: {
  prefix: string;
  initialJob: string | null;
  admin: boolean;
}) {
  const model = useResource<ActiveModel>(prefix + "/models/active");
  const cursor = useCursor(prefix + "/models");
  const registry = useResource<Page<RegistryModel>>(cursor.url);
  const [jobId, setJobId] = useState(initialJob);
  const job = useResource<RunJob>(jobId ? prefix + "/jobs/" + jobId : null);
  const [confirm, setConfirm] = useState(false);
  const metrics = model.data?.validation;
  const importance = model.data?.global_importance;
  const status = job.data?.status;
  const { reload: reloadJob } = job;
  const { reload: reloadRegistry } = registry;
  useEffect(() => {
    if (status === "succeeded") reloadRegistry();
    if (status !== "queued" && status !== "running") return;
    const timer = window.setTimeout(reloadJob, 2000);
    return () => window.clearTimeout(timer);
  }, [status, jobId, reloadJob, reloadRegistry]);
  async function train() {
    const candidate = await api<RunJob>(
      prefix + "/models/training-jobs",
      "POST",
    );
    setJobId(candidate.id);
    job.reload();
  }
  return (
    <>
      <Heading
        title="Model performance"
        description="Inspect deployed model validation, calibration and the candidate registry."
        action={
          admin ? (
            <Button onClick={() => setConfirm(true)}>
              <PlayIcon /> Train candidate
            </Button>
          ) : undefined
        }
      />
      <Confirm
        open={confirm}
        onOpenChange={setConfirm}
        title="Train a candidate model?"
        description="The worker trains and evaluates a candidate against the reference dataset. The deployed model is unchanged."
        actionLabel="Queue training"
        destructive={false}
        onConfirm={train}
      />
      <div className="stack">
        {model.loading ? (
          <Skeleton />
        ) : model.error ? (
          <Notice text={model.error} retry={model.reload} />
        ) : (
          model.data && (
            <>
              <section className="panel">
                <h2>Deployed · {model.data.family}</h2>
                <p>
                  <code>{model.data.model_version}</code> · threshold{" "}
                  {pct(model.data.threshold)}
                </p>
              </section>
              <Metrics
                items={[
                  { label: "Validation attempts", value: metrics?.rows ?? "—" },
                  {
                    label: "Validation PR-AUC",
                    value: metrics?.pr_auc_ap?.toFixed(3) ?? "—",
                  },
                  { label: "Validation recall", value: pct(metrics?.recall) },
                  {
                    label: "Validation Brier score",
                    value: metrics?.brier?.toFixed(3) ?? "—",
                  },
                ]}
              />
              <div className="grid-pair">
                <section className="panel">
                  <h2>Calibration</h2>
                  <p>
                    Mean prediction and observed failure rate by validation bin.
                  </p>
                  {metrics?.calibration?.length ? (
                    <div
                      className="chart"
                      role="region"
                      aria-label="Validation calibration chart"
                    >
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart
                          data={metrics.calibration}
                          accessibilityLayer
                        >
                          <CartesianGrid
                            stroke="var(--border)"
                            vertical={false}
                          />
                          <XAxis dataKey="bin" />
                          <YAxis
                            tickFormatter={(value) => pct(value)}
                            width={58}
                          />
                          <Tooltip contentStyle={tooltip} />
                          <Legend />
                          <Line
                            dataKey="mean_probability"
                            name="Mean prediction"
                            stroke="var(--accent)"
                            strokeWidth={2}
                            isAnimationActive={false}
                          />
                          <Line
                            dataKey="observed_rate"
                            name="Observed rate"
                            stroke="var(--danger-ink)"
                            strokeWidth={2}
                            isAnimationActive={false}
                          />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  ) : (
                    <Empty title="Calibration unavailable" />
                  )}
                </section>
                <section className="panel">
                  <h2>Global importance</h2>
                  <p>
                    {importance
                      ? `${importance.sample_count} training attempts · mean absolute contribution`
                      : "Importance was not published for this artifact."}
                  </p>
                  {importance && (
                    <ul className="plain-list activity-list">
                      {importance.features
                        .filter((f) => f.mean_absolute_contribution > 0)
                        .slice(0, 8)
                        .map((f) => (
                          <li key={f.feature}>
                            <span>{human(f.feature)}</span>
                            <strong>
                              {f.mean_absolute_contribution.toFixed(4)}
                            </strong>
                          </li>
                        ))}
                    </ul>
                  )}
                </section>
              </div>
            </>
          )
        )}
        {jobId && (
          <section className="panel">
            <h2>Background job</h2>
            <p>
              <code>{jobId}</code>
            </p>
            {job.loading ? (
              <Skeleton />
            ) : job.error ? (
              <Notice text={job.error} retry={job.reload} />
            ) : (
              job.data && (
                <>
                  <Badge value={job.data.status} />
                  {job.data.error_code && <p>{human(job.data.error_code)}</p>}
                  {job.data.result?.model_version && (
                    <p>
                      Candidate <code>{job.data.result.model_version}</code> ·
                      held-out PR-AUC{" "}
                      {job.data.result.evaluation?.test?.pr_auc_ap?.toFixed(
                        3,
                      ) ?? "Unavailable"}
                    </p>
                  )}
                </>
              )
            )}
            <Button variant="outline" onClick={reloadJob}>
              Refresh job
            </Button>
          </section>
        )}
        <div>
          <h2 className="mb-3">Organization model registry</h2>
          {registry.loading ? (
            <Skeleton />
          ) : registry.error ? (
            <Notice text={registry.error} retry={registry.reload} />
          ) : (
            <DataTable
              rows={registry.data?.items ?? []}
              empty="No registered model versions"
              caption="Model registry"
              search={(r) => `${r.model_name} ${r.version}`}
              cursor={registry.data?.next_cursor}
              next={() =>
                registry.data?.next_cursor &&
                cursor.next(registry.data.next_cursor)
              }
              previous={cursor.previous}
              columns={[
                {
                  title: "Model",
                  render: (r) => human(r.model_name),
                  sort: (r) => r.model_name,
                },
                {
                  title: "Version",
                  render: (r) => <code>{r.version}</code>,
                  sort: (r) => r.version,
                },
                {
                  title: "Artifact digest",
                  render: (r) => (
                    <code>{r.artifact_digest ?? "Unavailable"}</code>
                  ),
                },
                {
                  title: "MLflow provenance",
                  render: (r) =>
                    r.registry_info ? (
                      <details>
                        <summary>
                          Run {r.registry_info.run_id.slice(0, 12)} · registry
                          version {r.registry_info.registered_version}
                        </summary>
                        <p className="break-all">
                          Dataset manifest{" "}
                          {r.registry_info.dataset_manifest_sha256}
                        </p>
                        <p>
                          Feature schema{" "}
                          {r.registry_info.feature_schema_version}
                        </p>
                        <ul>
                          {Object.entries(r.registry_info.validation.rules).map(
                            ([rule, passed]) => (
                              <li key={rule}>
                                {human(rule)} · {passed ? "Passed" : "Failed"}
                              </li>
                            ),
                          )}
                        </ul>
                      </details>
                    ) : (
                      "Untracked baseline"
                    ),
                },
                {
                  title: "Promotion",
                  render: (r) => (
                    <Badge
                      value={
                        !r.registry_info
                          ? "untracked"
                          : r.registry_info.validation.eligible
                            ? "eligible for approval"
                            : "validation failed"
                      }
                    />
                  ),
                },
              ]}
            />
          )}
        </div>
        <MLMonitoring
          prefix={prefix}
          models={registry.data?.items ?? []}
          admin={admin}
          onDeployment={() => {
            model.reload();
            registry.reload();
          }}
        />
      </div>
    </>
  );
}
function PlayIcon() {
  return <Terminal size={17} />;
}

export function Administration({ prefix }: { prefix: string }) {
  type Audit = {
    event: string;
    user_id: string | null;
    subject_id: string | null;
    occurred_at: string;
  };
  const audit = useResource<Audit[]>(prefix + "/audit-events");
  const ready = useResource<{ status: string; database: string }>(
    "/health/ready",
  );
  return (
    <>
      <Heading
        title="Administration"
        description="Monitor service readiness and audit events for this organization."
      />
      <div className="stack">
        <section className="panel">
          <h2>Service readiness</h2>
          {ready.loading ? (
            <Skeleton />
          ) : ready.error ? (
            <Notice text={ready.error} retry={ready.reload} />
          ) : (
            ready.data && (
              <div className="flex flex-wrap gap-3">
                <span>
                  API <Badge value={ready.data.status} />
                </span>
                <span>
                  Database <Badge value={ready.data.database} />
                </span>
                <Button variant="outline" onClick={ready.reload}>
                  Check services
                </Button>
              </div>
            )
          )}
        </section>
        {audit.loading ? (
          <Skeleton />
        ) : audit.error ? (
          <Notice text={audit.error} retry={audit.reload} />
        ) : (
          <DataTable
            rows={(audit.data ?? []).map((row, index) => ({
              ...row,
              id: `${row.occurred_at}:${index}`,
            }))}
            search={(r) => `${r.event} ${r.user_id} ${r.subject_id}`}
            caption="Audit events"
            empty="No audit events"
            columns={[
              { title: "Event", render: (r) => r.event, sort: (r) => r.event },
              {
                title: "Actor",
                render: (r) => <code>{r.user_id ?? "System"}</code>,
              },
              {
                title: "Subject",
                render: (r) => <code>{r.subject_id ?? "—"}</code>,
              },
              {
                title: "Occurred",
                render: (r) => date(r.occurred_at),
                sort: (r) => r.occurred_at,
              },
            ]}
          />
        )}
      </div>
    </>
  );
}
