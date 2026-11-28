import {
  Activity,
  ArrowDownRight,
  ArrowRight,
  Bell,
  Box,
  BrainCircuit,
  Braces,
  ChevronRight,
  CircleGauge,
  Code2,
  FlaskConical,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  LayoutDashboard,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  Moon,
  Users,
  Workflow,
  Zap,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Organization } from "./account";
import type { Profile } from "./auth";
import type { ConnectedRepository } from "./github";
import { Button } from "./components/ui/button";
import { Modal } from "./components/ui/dialog";

type NavLink = {
  path: string;
  label: string;
  icon: typeof Activity;
  repo?: boolean;
  privileged?: boolean;
  admin?: boolean;
};
export const groups: { title: string; links: NavLink[] }[] = [
  {
    title: "Workspace",
    links: [
      { path: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
      {
        path: "/repositories",
        label: "Repository overview",
        icon: Box,
        repo: true,
      },
      { path: "/onboarding", label: "Connect repository", icon: Plus },
      {
        path: "/commits",
        label: "Commit history",
        icon: GitCommitHorizontal,
        repo: true,
      },
      {
        path: "/pull-requests",
        label: "Pull requests",
        icon: GitPullRequest,
        repo: true,
      },
      {
        path: "/automation",
        label: "GitHub automation",
        icon: Zap,
        repo: true,
      },
    ],
  },
  {
    title: "Intelligence",
    links: [
      { path: "/source", label: "Source analysis", icon: Code2, repo: true },
      {
        path: "/risk",
        label: "Risk prediction",
        icon: Activity,
        repo: true,
        privileged: true,
      },
      {
        path: "/dependencies",
        label: "Dependency graph",
        icon: Network,
        repo: true,
      },
      {
        path: "/test-optimizer",
        label: "Test optimizer",
        icon: FlaskConical,
        repo: true,
      },
      {
        path: "/explainability",
        label: "Explainable AI",
        icon: BrainCircuit,
        repo: true,
        privileged: true,
      },
      {
        path: "/releases",
        label: "Release risk",
        icon: GitBranch,
        repo: true,
        privileged: true,
      },
      {
        path: "/diagnosis",
        label: "Failure diagnosis",
        icon: Workflow,
        repo: true,
        privileged: true,
      },
    ],
  },
  {
    title: "Management",
    links: [
      { path: "/models", label: "Model performance", icon: CircleGauge },
      { path: "/notifications", label: "Notifications", icon: Bell },
      { path: "/profile", label: "Profile", icon: Settings },
      { path: "/organizations", label: "Organizations", icon: Users },
      {
        path: "/admin",
        label: "Administration",
        icon: ShieldCheck,
        admin: true,
      },
    ],
  },
];
export const navLinks = groups.flatMap((group) => group.links);

export function Brand({ href = "/" }: { href?: string }) {
  return (
    <a href={href} className="brand">
      <span className="brand-mark">
        <Activity size={20} strokeWidth={2.7} />
      </span>
      <span>
        CodePulse <strong>AI</strong>
      </span>
    </a>
  );
}

export function ThemeToggle({
  theme,
  onToggle,
}: {
  theme: string;
  onToggle: () => void;
}) {
  return (
    <Button
      size="icon"
      variant="ghost"
      aria-label={
        theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
      }
      onClick={onToggle}
    >
      {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
    </Button>
  );
}

type FrameProps = {
  path: string;
  profile: Profile;
  organization: Organization | undefined;
  organizations: Organization[];
  repository: ConnectedRepository | undefined;
  repositories: ConnectedRepository[];
  scope: (path: string, org?: string, repo?: string) => string;
  go: (path: string) => void;
  theme: string;
  toggle: () => void;
  signOut: () => void;
  children: ReactNode;
};

export function Frame({
  path,
  profile,
  organization,
  organizations,
  repository,
  repositories,
  scope,
  go,
  theme,
  toggle,
  signOut,
  children,
}: FrameProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [search, setSearch] = useState(false);
  const [term, setTerm] = useState("");
  const sidebar = useRef<HTMLElement>(null);
  const mobileToggle = useRef<HTMLButtonElement>(null);
  const authorized = (link: (typeof navLinks)[number]) =>
    (!link.admin || organization?.role === "administrator") &&
    (!link.privileged ||
      ["administrator", "developer", "engineering_manager"].includes(
        organization?.role ?? "",
      ));
  const active = navLinks.find((link) => link.path === path);
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setSearch(true);
      }
      if (
        event.key === "Escape" &&
        sidebar.current?.contains(document.activeElement)
      ) {
        setMobile(false);
        mobileToggle.current?.focus();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  useEffect(() => {
    if (mobile)
      sidebar.current?.querySelector<HTMLElement>(".nav-link")?.focus();
  }, [mobile]);
  const shown = navLinks.filter(
    (link) =>
      authorized(link) &&
      link.label.toLowerCase().includes(term.toLowerCase().trim()),
  );
  const matches = repositories.filter((repo) =>
    `${repo.owner}/${repo.name}`
      .toLowerCase()
      .includes(term.toLowerCase().trim()),
  );
  return (
    <div
      className={`workspace ${collapsed ? "sidebar-collapsed" : ""} ${mobile ? "mobile-open" : ""}`}
    >
      <a className="skip-link" href="#page-content">
        Skip to content
      </a>
      <button
        className="mobile-scrim"
        aria-label="Close navigation"
        onClick={() => {
          setMobile(false);
          mobileToggle.current?.focus();
        }}
      />
      <aside
        className="sidebar"
        aria-label="Workspace sidebar"
        ref={sidebar}
        onKeyDown={(event) => {
          if (!mobile || event.key !== "Tab") return;
          const controls = Array.from(
            sidebar.current?.querySelectorAll<HTMLElement>(
              "a[href], select, button:not(:disabled)",
            ) ?? [],
          ).filter((control) => control.getClientRects().length > 0);
          const first = controls.at(0),
            last = controls.at(-1);
          if (event.shiftKey && event.target === first) {
            event.preventDefault();
            last?.focus();
          }
          if (!event.shiftKey && event.target === last) {
            event.preventDefault();
            first?.focus();
          }
        }}
      >
        <div className="sidebar-brand">
          <Brand href={scope("/dashboard")} />
          <Button
            size="icon"
            variant="ghost"
            className="desktop-collapse"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((value) => !value)}
          >
            {collapsed ? (
              <PanelLeftOpen size={17} />
            ) : (
              <PanelLeftClose size={17} />
            )}
          </Button>
        </div>
        <div className="scope-controls">
          <label>
            <span>Workspace</span>
            <select
              aria-label="Workspace"
              value={organization?.id ?? ""}
              onChange={(event) => go(scope(path, event.target.value, ""))}
            >
              {!organization && (
                <option value="">
                  {organizations.length
                    ? "Select workspace"
                    : "No organization"}
                </option>
              )}
              {organizations.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Repository</span>
            <select
              aria-label="Repository"
              value={repository?.id ?? ""}
              onChange={(event) =>
                go(scope(path, organization?.id, event.target.value))
              }
            >
              {!repository && (
                <option value="">
                  {repositories.length ? "Select repository" : "No repository"}
                </option>
              )}
              {repository &&
                !repositories.some((item) => item.id === repository.id) && (
                  <option value={repository.id}>
                    {repository.owner}/{repository.name}
                  </option>
                )}
              {repositories.map((repo) => (
                <option key={repo.id} value={repo.id}>
                  {repo.owner}/{repo.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <nav className="sidebar-nav" aria-label="Workspace">
          {groups.map((group) => (
            <div className="nav-group" key={group.title}>
              <div className="nav-group-title">{group.title}</div>
              {group.links.filter(authorized).map((link) => (
                <a
                  href={scope(link.path)}
                  className="nav-link"
                  title={link.label}
                  key={link.path}
                  aria-current={path === link.path ? "page" : undefined}
                  onClick={() => setMobile(false)}
                >
                  <link.icon size={17} />
                  <span>{link.label}</span>
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-profile">
          <span className="avatar" aria-hidden>
            {profile.display_name.slice(0, 2).toUpperCase()}
          </span>
          <a href={scope("/profile")} title={profile.email}>
            {profile.display_name}
          </a>
        </div>
      </aside>
      <div className="workspace-body">
        <header className="topbar">
          <div className="breadcrumb">
            <Button
              size="icon"
              variant="ghost"
              className="mobile-toggle"
              ref={mobileToggle}
              aria-label={mobile ? "Close sidebar" : "Open sidebar"}
              aria-expanded={mobile}
              onClick={() => setMobile((v) => !v)}
            >
              <PanelLeftOpen size={18} />
            </Button>
            <span>{organization?.name ?? "Workspace"}</span>
            <ChevronRight size={13} />
            <strong>{active?.label ?? "Workspace"}</strong>
          </div>
          <div className="topbar-actions">
            <button
              className="command-button"
              aria-label="Search workspace"
              onClick={() => setSearch(true)}
            >
              <Search size={16} />
              <span>Search</span>
              <kbd>Ctrl K</kbd>
            </button>
            <ThemeToggle theme={theme} onToggle={toggle} />
            <Button asChild size="icon" variant="ghost">
              <a
                href={scope("/notifications")}
                aria-label="Notification center"
              >
                <Bell size={17} />
              </a>
            </Button>
            <Button variant="ghost" onClick={signOut}>
              Sign out
            </Button>
          </div>
        </header>
        <main className="workspace-content" id="page-content" tabIndex={-1}>
          {children}
        </main>
      </div>
      <Modal
        open={search}
        onOpenChange={(open) => {
          setSearch(open);
          if (!open) setTerm("");
        }}
        title="Search workspace"
        description="Jump to a tool or a connected repository."
      >
        <label className="search-field">
          <Search size={18} aria-hidden />
          <input
            autoFocus
            type="search"
            value={term}
            onChange={(event) => setTerm(event.target.value)}
            placeholder="Search pages and repositories…"
            aria-label="Search pages and repositories"
          />
        </label>
        <div className="command-results">
          {shown.map((link) => (
            <Button
              key={link.path}
              variant="ghost"
              className="justify-start"
              onClick={() => {
                go(scope(link.path));
                setSearch(false);
                setTerm("");
              }}
            >
              <link.icon size={16} />
              {link.label}
            </Button>
          ))}
          {matches.map((repo) => (
            <Button
              key={repo.id}
              variant="ghost"
              className="justify-start"
              onClick={() => {
                go(scope("/repositories", organization?.id, repo.id));
                setSearch(false);
                setTerm("");
              }}
            >
              <Box size={16} />
              {repo.owner}/{repo.name}
            </Button>
          ))}
          {!shown.length && !matches.length && (
            <p>No matching pages or repositories.</p>
          )}
        </div>
      </Modal>
    </div>
  );
}

export function Landing({
  theme,
  toggle,
  signedIn,
}: {
  theme: string;
  toggle: () => void;
  signedIn: boolean;
}) {
  return (
    <div className="landing">
      <header className="landing-header">
        <Brand />
        <nav aria-label="Public navigation">
          <a href="#capabilities">Capabilities</a>
          <ThemeToggle theme={theme} onToggle={toggle} />
          <a href={signedIn ? "/dashboard" : "/login"}>
            {signedIn ? "Workspace" : "Sign in"}
          </a>
          <Button asChild>
            <a href={signedIn ? "/dashboard" : "/register"}>
              {signedIn ? "Open workspace" : "Get started"}
              <ArrowRight size={15} />
            </a>
          </Button>
        </nav>
      </header>
      <main>
        <section className="hero">
          <div className="hero-copy">
            <div className="eyebrow">
              <span /> CHANGE INTELLIGENCE
            </div>
            <h1>
              Know what changes.
              <br />
              <em>See what’s at risk.</em>
            </h1>
            <p>
              Trace the impact of a commit, prioritize regression tests, and
              review release risk with evidence from your repository and CI
              history.
            </p>
            <div className="hero-actions">
              <Button asChild size="large">
                <a href={signedIn ? "/dashboard" : "/register"}>
                  Open your workspace <ArrowRight size={16} />
                </a>
              </Button>
              <Button asChild size="large" variant="outline">
                <a href="#capabilities">
                  Explore capabilities <ArrowDownRight size={16} />
                </a>
              </Button>
            </div>
          </div>
          <div className="hero-visual" aria-hidden="true">
            <div className="signal-screen">
              <div className="signal-toolbar">
                <i />
                <i />
                <i />
                <span>CHANGE TRACE</span>
              </div>
              <div className="signal-grid">
                <div className="signal-trace" />
              </div>
              <div className="signal-footer">Commit → Impact → Evidence</div>
            </div>
            <div className="visual-chip chip-commit">
              <GitCommitHorizontal size={18} /> Commit
            </div>
            <div className="visual-chip chip-tests">
              <FlaskConical size={18} /> Regression tests
            </div>
            <div className="visual-chip chip-release">
              <ShieldCheck size={18} /> Release evidence
            </div>
            <div className="visual-chip chip-graph">
              <Network size={18} /> Dependency impact
            </div>
          </div>
        </section>
        <section id="capabilities" className="landing-capabilities">
          <div className="eyebrow">
            <span /> ENGINEERING WORKFLOWS
          </div>
          <h2>From change to release.</h2>
          <div className="capability-grid">
            {[
              {
                icon: Network,
                title: "Understand impact",
                text: "Explore affected modules and static dependency edges before you review a change.",
              },
              {
                icon: Zap,
                title: "Focus testing effort",
                text: "Prioritize regression tests within an execution budget and review evidence gaps.",
              },
              {
                icon: Braces,
                title: "Inspect the risk signal",
                text: "Read prediction attributions, verified CI history, and release diagnosis hypotheses.",
              },
            ].map((item) => (
              <article className="panel" key={item.title}>
                <item.icon size={22} />
                <h3>{item.title}</h3>
                <p>{item.text}</p>
              </article>
            ))}
          </div>
        </section>
      </main>
      <footer className="landing-footer">
        <Brand />
        <a href="/api/v1/docs">
          API documentation <ArrowDownRight size={14} />
        </a>
      </footer>
    </div>
  );
}
