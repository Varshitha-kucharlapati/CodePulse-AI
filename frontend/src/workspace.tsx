import { OrganizationsPage, ProfilePage, type Organization } from "./account";
import type { Profile } from "./auth";
import { Automation } from "./automation";
import { Button } from "./components/ui/button";
import { DependencyGraph } from "./dependencies";
import type { ConnectedRepository } from "./github";
import {
  Administration,
  Commits,
  Dashboard,
  Heading,
  Models,
  Notifications,
  Onboarding,
  Overview,
  PullRequests,
} from "./pages";
import { ReleaseRisk } from "./release";
import { RiskAnalysis } from "./risk";
import { Frame, navLinks } from "./shell";
import { Explainability, Optimizer, SourceAnalysis } from "./tools";
import { Empty, Notice, Skeleton, useResource } from "./ui";
export default function Workspace({
  path,
  params,
  profile,
  update,
  go,
  signOut,
  theme,
  toggle,
}: {
  path: string;
  params: URLSearchParams;
  profile: Profile;
  update: (profile: Profile) => void;
  go: (url: string) => void;
  signOut: () => void;
  theme: string;
  toggle: () => void;
}) {
  const organizations = useResource<Organization[]>("/organizations");
  const requestedOrg = params.get("org");
  const requestedRepo = params.get("repo");
  const org = requestedOrg
    ? organizations.data?.find((item) => item.id === requestedOrg)
    : organizations.data?.[0];
  const prefix = org ? `/organizations/${org.id}` : "";
  const repositories = useResource<ConnectedRepository[]>(
    org ? prefix + "/repositories" : null,
  );
  const listed = requestedRepo
    ? repositories.data?.find((item) => item.id === requestedRepo)
    : repositories.data?.[0];
  const directRepo = useResource<ConnectedRepository>(
    org && requestedRepo && repositories.data && !listed
      ? `${prefix}/repositories/${encodeURIComponent(requestedRepo)}`
      : null,
  );
  const repo = listed ?? directRepo.data;
  const repoPath = repo ? prefix + "/repositories/" + repo.id : null;
  const privileged = [
    "administrator",
    "developer",
    "engineering_manager",
  ].includes(org?.role ?? "");
  const admin = org?.role === "administrator";
  const active = navLinks.find((item) => item.path === path);
  const showPath = active?.path ?? path;
  function scope(next: string, orgId = org?.id, repoId = repo?.id) {
    const search = new URLSearchParams();
    if (orgId) search.set("org", orgId);
    if (repoId) search.set("repo", repoId);
    return search.size ? `${next}?${search}` : next;
  }
  function link(next: string, values?: Record<string, string>) {
    const url = new URL(scope(next), location.origin);
    for (const [key, value] of Object.entries(values ?? {}))
      url.searchParams.set(key, value);
    return url.pathname + url.search;
  }
  const base = params.get("base") ?? "";
  const head = params.get("head") ?? "";
  const sha = params.get("sha") ?? head;

  function screen() {
    if (!active)
      return (
        <div className="panel">
          <Empty title="Page not found">
            <Button asChild>
              <a href={scope("/dashboard")}>Back to dashboard</a>
            </Button>
          </Empty>
        </div>
      );
    if (path === "/profile" || path === "/settings")
      return (
        <div className="panel">
          <ProfilePage profile={profile} update={update} signedOut={signOut} />
        </div>
      );
    if (path === "/organizations")
      return (
        <div className="panel">
          <OrganizationsPage
            initialOrganization={org?.id}
            onChanged={(id) => {
              organizations.reload();
              go(scope("/organizations", id, ""));
            }}
          />
        </div>
      );
    if (organizations.loading) return <Skeleton />;
    if (organizations.error)
      return <Notice text={organizations.error} retry={organizations.reload} />;
    if (path === "/onboarding")
      return (
        <Onboarding
          organization={org}
          scope={scope}
          connected={(record) => {
            repositories.reload();
            go(scope("/repositories", org?.id, record.id));
          }}
        />
      );
    if (requestedOrg && !org)
      return (
        <Notice text="The requested organization is unavailable. Select another workspace." />
      );
    if (path === "/dashboard" && repositories.loading) return <Skeleton />;
    if (path === "/dashboard" && repositories.error)
      return <Notice text={repositories.error} retry={repositories.reload} />;
    if (path === "/dashboard")
      return (
        <Dashboard
          organization={org}
          repositories={repositories.data ?? []}
          repository={repo}
          repoPath={repoPath}
          scope={scope}
        />
      );
    if (!org)
      return (
        <Empty title="Create an organization to continue">
          <Button asChild>
            <a href="/organizations">Open organizations</a>
          </Button>
        </Empty>
      );
    if ((active.admin && !admin) || (active.privileged && !privileged))
      return (
        <div className="panel">
          <Empty title="Your current workspace role does not permit this page">
            <Button asChild variant="outline">
              <a href={scope("/dashboard")}>Back to dashboard</a>
            </Button>
          </Empty>
        </div>
      );
    if (path === "/models")
      return (
        <Models
          key={prefix + ":" + (params.get("job") ?? "")}
          prefix={prefix}
          initialJob={params.get("job")}
          admin={admin}
        />
      );
    if (path === "/notifications")
      return <Notifications prefix={prefix} link={link} />;
    if (path === "/admin") return <Administration prefix={prefix} />;
    if (repositories.loading || directRepo.loading) return <Skeleton />;
    if (directRepo.error)
      return <Notice text={directRepo.error} retry={directRepo.reload} />;
    if (repositories.error)
      return <Notice text={repositories.error} retry={repositories.reload} />;
    if (!repo || !repoPath)
      return (
        <>
          <Heading
            title={active.label}
            description="Select a connected repository to use this tool."
          />
          <div className="panel">
            <Empty title="No repository connected">
              <Button asChild>
                <a href={scope("/onboarding")}>Connect repository</a>
              </Button>
            </Empty>
          </div>
        </>
      );
    switch (path) {
      case "/repositories":
        return (
          <Overview
            repo={repo}
            prefix={prefix}
            canSync={privileged}
            scope={scope}
            link={link}
          />
        );
      case "/commits":
        return <Commits repoPath={repoPath} link={link} />;
      case "/automation":
        return (
          <Automation
            repoPath={repoPath}
            selected={params.get("delivery")}
            link={link}
          />
        );
      case "/pull-requests":
        return (
          <PullRequests
            repoPath={repoPath}
            selected={params.get("number")}
            link={link}
          />
        );
      case "/source":
        return <SourceAnalysis repoPath={repoPath} base={base} head={head} />;
      case "/risk":
        return (
          <>
            <Heading
              title="Software risk prediction"
              description="Generate a calibrated CI failure estimate for an imported commit."
              action={
                <Button asChild variant="outline">
                  <a href={scope("/explainability")}>Saved explanations</a>
                </Button>
              }
            />
            <div className="panel">
              <RiskAnalysis path={repoPath} standalone sha={sha} />
            </div>
          </>
        );
      case "/dependencies":
        return (
          <>
            <Heading
              title="Dependency graph"
              description="Explore static import and call relationships and trace the impact of a change."
            />
            <div className="panel">
              <DependencyGraph
                path={repoPath}
                base={base}
                head={head}
                standalone
              />
            </div>
          </>
        );
      case "/test-optimizer":
        return <Optimizer repoPath={repoPath} base={base} head={head} />;
      case "/explainability":
        return (
          <Explainability
            repoPath={repoPath}
            prefix={prefix}
            link={link}
            selected={params.get("prediction")}
          />
        );
      case "/releases":
      case "/diagnosis":
        return (
          <>
            <Heading
              title={
                path === "/diagnosis"
                  ? "Failure diagnosis"
                  : "Release risk assessment"
              }
              description={
                path === "/diagnosis"
                  ? "Rank hypotheses using imported failures, stack frames and changed modules."
                  : "Compare evidence from two release revisions for a human review."
              }
            />
            <div className="panel">
              <ReleaseRisk
                path={repoPath}
                standalone
                diagnosis={path === "/diagnosis"}
                build={params.get("build") ?? ""}
                sha={sha}
              />
            </div>
          </>
        );
      default:
        return null;
    }
  }

  return (
    <Frame
      path={showPath}
      profile={profile}
      organization={org}
      organizations={organizations.data ?? []}
      repository={repo}
      repositories={repositories.data ?? []}
      scope={scope}
      go={go}
      theme={theme}
      toggle={toggle}
      signOut={signOut}
    >
      <div
        key={
          path === "/organizations"
            ? path
            : `${path}:${org?.id}:${repo?.id}:${base}:${head}:${sha}`
        }
        className="stack"
      >
        {screen()}
      </div>
    </Frame>
  );
}
