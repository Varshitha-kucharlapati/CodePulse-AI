import { lazy, Suspense, useEffect, useState, type MouseEvent } from "react";
import { createRoot } from "react-dom/client";
import { AccountPage, HealthStatus } from "./account";
import { api, logout, refresh, type Profile } from "./auth";
import { Brand, Landing, ThemeToggle, navLinks } from "./shell";
import { Notice, Skeleton, message } from "./ui";
import "./style.css";

const Workspace = lazy(() => import("./workspace"));
const address = () => location.pathname + location.search;
function App() {
  const [current, setCurrent] = useState(address);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [github, setGithub] = useState(false);
  const [error, setError] = useState("");
  const [theme, setTheme] = useState(() => {
    const stored = localStorage.getItem("codepulse-theme");
    return stored === "light" || stored === "dark"
      ? stored
      : matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light";
  });
  const url = new URL(current, location.origin);
  const route = url.pathname === "/settings" ? "/profile" : url.pathname;
  const authPage = route === "/login" || route === "/register";
  const protectedPage = route !== "/" && !authPage;
  function go(next: string, replace = false) {
    if (next === address()) return;
    if (replace) history.replaceState(null, "", next);
    else history.pushState(null, "", next);
    setCurrent(address());
    window.scrollTo(0, 0);
  }
  useEffect(() => {
    let live = true;
    void refresh()
      .then(async (restored) => {
        if (restored) {
          const user = await api<Profile>("/users/me");
          if (live) setProfile(user);
        }
      })
      .catch((failure) => {
        if (live) setError(message(failure));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    void api<{ github: boolean }>("/auth/options").then(
      (result) => {
        if (live) setGithub(result.github);
      },
      () => {},
    );
    const pop = () => setCurrent(address());
    const expired = () => {
      setProfile(null);
      if (
        location.pathname !== "/" &&
        !["/login", "/register"].includes(location.pathname)
      ) {
        history.replaceState(
          null,
          "",
          "/login?" + new URLSearchParams({ next: address() }),
        );
        setCurrent(address());
      }
    };
    window.addEventListener("popstate", pop);
    window.addEventListener("codepulse-session-expired", expired);
    return () => {
      live = false;
      window.removeEventListener("popstate", pop);
      window.removeEventListener("codepulse-session-expired", expired);
    };
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  useEffect(() => {
    if (!loading && !profile && protectedPage) {
      history.replaceState(
        null,
        "",
        "/login?" + new URLSearchParams({ next: current }),
      );
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  }, [loading, profile, protectedPage, current]);
  useEffect(() => {
    const page = navLinks.find((link) => link.path === route);
    document.title = page
      ? `${page.label} · CodePulse AI`
      : route === "/login"
        ? "Sign in · CodePulse AI"
        : route === "/register"
          ? "Register · CodePulse AI"
          : "CodePulse AI";
  }, [route]);
  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    localStorage.setItem("codepulse-theme", next);
    setTheme(next);
  }
  function navigate(event: MouseEvent<HTMLDivElement>) {
    if (
      event.defaultPrevented ||
      event.button ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    const anchor = (event.target as Element).closest("a");
    if (
      anchor?.origin === location.origin &&
      !anchor.pathname.startsWith("/api/") &&
      !anchor.hash &&
      !anchor.target &&
      !anchor.download
    ) {
      event.preventDefault();
      go(anchor.pathname + anchor.search);
    }
  }
  function signedOut() {
    setProfile(null);
    go("/login");
  }
  function requestLogout() {
    void logout().then(signedOut, (error) => setError(message(error)));
  }
  return (
    <div onClick={navigate}>
      {error && <Notice text={error} />}
      {route === "/" ? (
        <Landing theme={theme} toggle={toggle} signedIn={Boolean(profile)} />
      ) : loading ? (
        <div className="account-shell">
          <Brand />
          <div className="account-card">
            <Skeleton />
          </div>
        </div>
      ) : profile && protectedPage ? (
        <Suspense
          fallback={
            <div className="account-card">
              <Skeleton />
            </div>
          }
        >
          <Workspace
            path={route}
            params={url.searchParams}
            profile={profile}
            update={setProfile}
            go={go}
            signOut={requestLogout}
            theme={theme}
            toggle={toggle}
          />
        </Suspense>
      ) : (
        <div className="account-shell">
          <header className="account-header">
            <Brand />
            <ThemeToggle theme={theme} onToggle={toggle} />
          </header>
          <main className="account-body">
            <div className="account-card panel">
              <AccountPage
                key={route}
                github={github}
                register={route === "/register"}
                signedIn={(user) => {
                  setProfile(user);
                  setError("");
                  const next = url.searchParams.get("next");
                  const nextPath = next?.split("?")[0];
                  go(
                    next && navLinks.some((link) => link.path === nextPath)
                      ? next
                      : "/profile",
                  );
                }}
              />
              <HealthStatus />
            </div>
            <aside className="account-aside" aria-hidden="true">
              <div className="eyebrow">
                <span /> CODEPULSE WORKSPACE
              </div>
              <h2>Connect code changes to release evidence.</h2>
              <div className="auth-flow">
                <span>Import a repository</span>
                <i />
                <span>Analyze a change</span>
                <i />
                <span>Review CI evidence</span>
              </div>
            </aside>
          </main>
        </div>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
