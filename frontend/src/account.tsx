import { useEffect, useState, type FormEvent } from "react";
import { api, authenticate, roles, type Profile, type Role } from "./auth";
import {
  ConnectGitHub,
  GitHubRepository,
  type ConnectedRepository,
} from "./github";
import { Confirm } from "./ui";

export type Organization = {
  id: string;
  name: string;
  slug: string;
  role: Role | "viewer";
};
type Repository = ConnectedRepository;
type Member = { user_id: string; display_name: string; role: Role | "viewer" };

export function errorMessage(error: unknown) {
  return error instanceof Error
    ? error.message
    : "The request could not be completed.";
}

export function Form({
  children,
  action,
  label,
}: {
  children: React.ReactNode;
  action: (data: FormData) => Promise<void>;
  label: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await action(new FormData(event.currentTarget));
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)}>
      {children}
      {error && <p role="alert">{error}</p>}
      <button type="submit" disabled={busy}>
        {label}
      </button>
    </form>
  );
}

export function AccountPage({
  register,
  github,
  signedIn,
}: {
  register: boolean;
  github: boolean;
  signedIn: (profile: Profile) => void;
}) {
  return (
    <section>
      <h1>{register ? "Create an account" : "Sign in"}</h1>
      {!register &&
        new URLSearchParams(location.search).get("github") === "failed" && (
          <p role="alert">GitHub sign-in could not be completed.</p>
        )}
      <Form
        label={register ? "Create account" : "Sign in"}
        action={async (data) => {
          await authenticate(
            register ? "register" : "login",
            Object.fromEntries(data),
          );
          signedIn(await api<Profile>("/auth/me"));
        }}
      >
        {register && (
          <label>
            Display name
            <input
              name="display_name"
              autoComplete="name"
              required
              maxLength={200}
            />
          </label>
        )}
        <label>
          Email
          <input
            name="email"
            type="email"
            autoComplete="email"
            required
            maxLength={254}
          />
        </label>
        <label>
          Password
          <input
            name="password"
            type="password"
            autoComplete={register ? "new-password" : "current-password"}
            required
            minLength={register ? 12 : undefined}
            maxLength={128}
          />
        </label>
        {register && <small>Use at least 12 characters.</small>}
      </Form>
      {github && (
        <p>
          <a href="/api/v1/auth/github/start">Continue with GitHub</a>
        </p>
      )}
      <p>
        {register ? "Already have an account? " : "New to CodePulse? "}
        <a
          href={
            (register ? "/login" : "/register") +
            (new URLSearchParams(location.search).has("next")
              ? "?" +
                new URLSearchParams({
                  next: new URLSearchParams(location.search).get("next")!,
                })
              : "")
          }
        >
          {register ? "Sign in" : "Create an account"}
        </a>
      </p>
    </section>
  );
}

export function ProfilePage({
  profile,
  update,
  signedOut,
}: {
  profile: Profile;
  update: (profile: Profile) => void;
  signedOut: () => void;
}) {
  const [saved, setSaved] = useState(false);
  return (
    <section>
      <h1>Profile</h1>
      <p>
        {profile.email}
        {profile.github_connected && " · GitHub account"}
      </p>
      <p>
        Account ID <code>{profile.id}</code>
      </p>
      <Form
        label="Save profile"
        action={async (data) => {
          update(
            await api<Profile>("/auth/me", "PATCH", {
              display_name: data.get("display_name"),
            }),
          );
          setSaved(true);
        }}
      >
        <label>
          Display name
          <input
            name="display_name"
            defaultValue={profile.display_name}
            required
            maxLength={200}
          />
        </label>
      </Form>
      {saved && <p role="status">Profile saved.</p>}
      {!profile.github_connected && (
        <>
          <h2>Change password</h2>
          <Form
            label="Change password"
            action={async (data) => {
              await api("/auth/password", "POST", Object.fromEntries(data));
              signedOut();
            }}
          >
            <label>
              Current password
              <input
                name="current_password"
                type="password"
                autoComplete="current-password"
                required
                maxLength={128}
              />
            </label>
            <label>
              New password
              <input
                name="new_password"
                type="password"
                autoComplete="new-password"
                required
                minLength={12}
                maxLength={128}
              />
            </label>
          </Form>
        </>
      )}
    </section>
  );
}

function OrganizationDetails({ organization }: { organization: Organization }) {
  const [removing, setRemoving] = useState<Member>();
  const [repos, setRepos] = useState<Repository[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState("");
  const prefix = `/organizations/${organization.id}`;
  const admin = organization.role === "administrator";
  const canSync =
    admin ||
    organization.role === "developer" ||
    organization.role === "engineering_manager";

  useEffect(() => {
    let active = true;
    void api<Repository[]>(prefix + "/repositories").then(
      (result) => {
        if (active)
          setRepos((current) => [
            ...result.filter(
              (row) => !current.some((item) => item.id === row.id),
            ),
            ...current,
          ]);
      },
      (error) => {
        if (active) setError(errorMessage(error));
      },
    );
    if (admin)
      void api<Member[]>(prefix + "/members").then(
        (result) => {
          if (active) setMembers(result);
        },
        (error) => {
          if (active) setError(errorMessage(error));
        },
      );
    return () => {
      active = false;
    };
  }, [prefix, admin]);

  return (
    <section>
      <h2>{organization.name}</h2>
      <p>
        {organization.role === "viewer" ? "Viewer" : roles[organization.role]}
      </p>
      {error && <p role="alert">{error}</p>}
      <h3>Repositories</h3>
      {repos.length ? (
        <ul>
          {repos.map((repo) => (
            <GitHubRepository
              key={repo.id}
              repository={repo}
              prefix={prefix}
              canSync={canSync}
            />
          ))}
        </ul>
      ) : (
        <p>No repositories listed.</p>
      )}
      {admin && (
        <ConnectGitHub
          prefix={prefix}
          connected={(repo) =>
            setRepos((rows) => [
              ...rows.filter((row) => row.id !== repo.id),
              repo,
            ])
          }
        />
      )}
      {admin && (
        <>
          <h3>Members</h3>
          <Confirm
            open={Boolean(removing)}
            onOpenChange={(open) => !open && setRemoving(undefined)}
            title="Remove this member?"
            description={
              removing
                ? `${removing.display_name} will lose access to this organization.`
                : ""
            }
            actionLabel="Remove member"
            onConfirm={async () => {
              if (!removing) return;
              await api(prefix + "/members/" + removing.user_id, "DELETE");
              setMembers((current) =>
                current.filter((row) => row.user_id !== removing.user_id),
              );
              setRemoving(undefined);
            }}
          />
          <ul>
            {members.map((member) => (
              <li key={member.user_id}>
                {member.display_name} ·{" "}
                {member.role === "viewer" ? "Viewer" : roles[member.role]}
                <button type="button" onClick={() => setRemoving(member)}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
          <Form
            label="Save member role"
            action={async (data) => {
              await api(
                prefix +
                  "/members/" +
                  encodeURIComponent(String(data.get("user_id"))),
                "PUT",
                { role: data.get("role") },
              );
              setMembers(await api<Member[]>(prefix + "/members"));
            }}
          >
            <label>
              Account ID
              <input name="user_id" required maxLength={36} />
            </label>
            <label>
              Role
              <select name="role">
                {Object.entries(roles).map(([value, label]) => (
                  <option value={value} key={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </Form>
        </>
      )}
    </section>
  );
}

export function OrganizationsPage({
  initialOrganization,
  onChanged,
}: { initialOrganization?: string; onChanged?: (id: string) => void } = {}) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void api<Organization[]>("/organizations").then(
      (rows) => {
        if (active) {
          setOrganizations(rows);
          setSelected(
            rows.some((row) => row.id === initialOrganization)
              ? initialOrganization!
              : (rows[0]?.id ?? ""),
          );
        }
      },
      (error) => {
        if (active) setError(errorMessage(error));
      },
    );
    return () => {
      active = false;
    };
  }, [initialOrganization]);
  const organization = organizations.find((row) => row.id === selected);
  return (
    <>
      <h1>Organizations</h1>
      {error && <p role="alert">{error}</p>}
      {organizations.length > 0 && (
        <label>
          Organization
          <select
            value={selected}
            onChange={(event) => {
              setSelected(event.target.value);
              onChanged?.(event.target.value);
            }}
          >
            {organizations.map((row) => (
              <option value={row.id} key={row.id}>
                {row.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {organization && (
        <OrganizationDetails
          key={organization.id}
          organization={organization}
        />
      )}
      <h2>Create an organization</h2>
      <Form
        label="Create organization"
        action={async (data) => {
          const row = await api<Organization>(
            "/organizations",
            "POST",
            Object.fromEntries(data),
          );
          setOrganizations((current) => [...current, row]);
          setSelected(row.id);
          onChanged?.(row.id);
        }}
      >
        <label>
          Organization name
          <input name="name" required maxLength={200} />
        </label>
        <label>
          Organization slug
          <input
            name="slug"
            required
            pattern="[a-z0-9]+(-[a-z0-9]+)*"
            minLength={2}
            maxLength={100}
          />
        </label>
      </Form>
    </>
  );
}

export function HealthStatus() {
  const [status, setStatus] = useState("Checking services…");
  useEffect(() => {
    const controller = new AbortController();
    async function probe() {
      try {
        const response = await fetch("/api/v1/health/ready", {
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(5000),
          ]),
        });
        const body = await response.json();
        if (!controller.signal.aborted) {
          setStatus(
            response.ok && body.database === "up"
              ? "API and database are ready."
              : response.status === 503 && body.database === "down"
                ? "API is reachable. Database is unavailable."
                : "Could not reach the API.",
          );
        }
      } catch {
        if (!controller.signal.aborted) setStatus("Could not reach the API.");
      }
    }
    void probe();
    const interval = window.setInterval(probe, 10000);
    return () => {
      controller.abort();
      window.clearInterval(interval);
    };
  }, []);
  return (
    <footer className="service-status">
      <small>{status}</small>
    </footer>
  );
}
