import { useState, type FormEvent } from "react";
import { DependencyGraph } from "./dependencies";
import { api } from "./auth";
import { ReleaseRisk } from "./release";
import { RiskAnalysis } from "./risk";

export type ConnectedRepository = {
  id: string;
  name: string;
  default_branch?: string | null;
  owner: string;
  github?: { private: boolean } | null;
  sync?: SyncReport | null;
};

type SyncReport = {
  status: "complete" | "partial";
  counts: Record<string, number>;
  issues: Record<string, number>;
  retry_after: number | null;
};

const labels: Record<string, string> = {
  branches: "Branches",
  commits: "Commits",
  changed_files: "Commit files",
  pull_requests: "Pull requests",
  workflow_attempts: "Workflow attempts",
  test_executions: "Test executions",
};

function message(error: unknown) {
  return error instanceof Error ? error.message : "GitHub request failed.";
}

export function ConnectGitHub({
  prefix,
  connected,
}: {
  prefix: string;
  connected: (repository: ConnectedRepository) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const repository = String(data.get("repository")).trim();
    if (
      !/^[A-Za-z0-9][A-Za-z0-9-]{0,99}\/[A-Za-z0-9_.-]{1,100}$/.test(
        repository,
      ) ||
      /\/\.{1,2}$/.test(repository)
    ) {
      setError("Enter a GitHub repository as owner/name.");
      return;
    }
    const [owner, name] = repository.split("/");
    setError("");
    setBusy(true);
    try {
      connected(
        await api<ConnectedRepository>(
          prefix + "/github/repositories",
          "POST",
          {
            owner,
            name,
            installation_id: data.get("installation_id") || null,
          },
        ),
      );
      form.reset();
    } catch (error) {
      setError(message(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)}>
      <label>
        GitHub repository
        <input
          name="repository"
          placeholder="owner/repository"
          required
          maxLength={201}
          pattern="[A-Za-z0-9][A-Za-z0-9\-]*/[A-Za-z0-9_.\-]+"
        />
      </label>
      <label>
        GitHub App installation ID (optional)
        <input
          name="installation_id"
          inputMode="numeric"
          pattern="[0-9]+"
          maxLength={19}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={busy}>
        {busy ? "Connecting…" : "Connect GitHub repository"}
      </button>
    </form>
  );
}

function SyncSummary({ report }: { report: SyncReport }) {
  return (
    <>
      <p role="status">
        {report.status === "complete"
          ? "GitHub sync complete."
          : "GitHub sync saved with gaps."}
      </p>
      {Object.keys(report.counts).length > 0 && (
        <small>
          {Object.entries(report.counts)
            .map(([key, count]) => `${labels[key] ?? key}: ${count}`)
            .join(" · ")}
        </small>
      )}
      {Object.keys(report.issues).length > 0 && (
        <details>
          <summary>Import gaps</summary>
          <ul>
            {Object.entries(report.issues).map(([key, count]) => (
              <li key={key}>
                {key.replaceAll("_", " ").replace(":", " — ")} ({count})
              </li>
            ))}
          </ul>
        </details>
      )}
      {report.retry_after && (
        <p>
          GitHub asked CodePulse to wait {report.retry_after} seconds before
          retrying.
        </p>
      )}
    </>
  );
}

export function GitHubRepository({
  repository,
  prefix,
  canSync,
  showTools = true,
  onSynced,
}: {
  repository: ConnectedRepository;
  prefix: string;
  canSync: boolean;
  showTools?: boolean;
  onSynced?: () => void;
}) {
  const [report, setReport] = useState(repository.sync);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function synchronize() {
    setBusy(true);
    setError("");
    try {
      type SyncJob = {
        id: string;
        status: "queued" | "running" | "succeeded" | "failed";
        result: SyncReport | null;
        error_code: string | null;
      };
      let job = await api<SyncJob>(
        `${prefix}/github/repositories/${repository.id}/sync`,
        "POST",
        {},
      );
      for (
        let attempt = 0;
        attempt < 120 && (job.status === "queued" || job.status === "running");
        attempt++
      ) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        job = await api<SyncJob>(`${prefix}/jobs/${job.id}`);
      }
      if (job.status === "succeeded" && job.result) {
        setReport(job.result);
        onSynced?.();
      } else if (job.status === "failed")
        throw new Error(
          job.error_code?.replaceAll("_", " ") ?? "Synchronization failed.",
        );
      else
        throw new Error(
          `Synchronization is still queued or running. Job ID ${job.id}.`,
        );
    } catch (error) {
      setError(message(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li>
      {repository.owner}/{repository.name}
      {repository.github && canSync && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void synchronize()}
        >
          {busy ? "Syncing…" : "Sync GitHub"}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {showTools && (
        <DependencyGraph path={prefix + "/repositories/" + repository.id} />
      )}
      {showTools && canSync && (
        <RiskAnalysis path={prefix + "/repositories/" + repository.id} />
      )}
      {showTools && canSync && (
        <ReleaseRisk path={prefix + "/repositories/" + repository.id} />
      )}
      {report && <SyncSummary report={report} />}
    </li>
  );
}
