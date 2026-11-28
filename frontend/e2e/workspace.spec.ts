import { expect, test, type Page } from "@playwright/test";

const api = "/api/v1";
const org = api + "/organizations/team";
const repo = org + "/repositories/repo";
const base = "a".repeat(40);
const head = "b".repeat(40);
const now = "2026-11-27T12:00:00Z";
const commit = {
  id: "commit",
  sha: head,
  message: "Improve checkout",
  author_name: "Developer",
  committed_at: now,
};
const prediction = {
  id: "pred",
  commit_sha: head,
  model_version_id: "model",
  risk_score: 0.17,
  created_at: now,
};
const pull = {
  id: "pull",
  number: 18,
  title: "Update checkout flow",
  state: "merged",
  base_ref: "main",
  head_ref: "checkout",
  base_commit_sha: base,
  head_commit_sha: head,
  github_updated_at: now,
};
const delivery = {
  id: "delivery",
  event: "pull_request",
  head_sha: head,
  status: "succeeded",
  created_at: now,
  pull_number: 18,
  error_code: null,
  publication: { check_id: 42 },
  result: {
    limitations: [],
    source: { summary: { changed_files: 1, added_lines: 2, deleted_lines: 1 } },
    dependency_impact: {
      head: {
        changed: ["checkout"],
        affected: [{ module: "tests.test_checkout" }],
      },
    },
    test_recommendations: {
      budget_ms: 2000,
      estimated_selected_ms: 1250,
      selected: [{ test_id: "checkout", name: "test_checkout" }],
      wider_testing_recommended: false,
    },
    prediction: {
      status: "insufficient_data",
      reason: "no_verified_prior_build_outcome_in_window",
    },
  },
};

async function fixtures(page: Page) {
  const calls: string[] = [];
  let readAt: string | null = null;
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    calls.push(route.request().method() + " " + path);
    const body =
      route.request().method() === "POST" && route.request().postData()
        ? route.request().postDataJSON()
        : null;
    let response: unknown;
    if (path === api + "/auth/refresh")
      response = { access_token: "playwright", user_id: "tester" };
    else if (path === api + "/users/me")
      response = {
        id: "tester",
        display_name: "Nora Patel",
        email: "nora@example.com",
        github_connected: false,
      };
    else if (path === api + "/auth/options") response = { github: false };
    else if (path === api + "/organizations")
      response = [
        {
          id: "team",
          slug: "team",
          name: "Platform Engineering",
          role: "administrator",
        },
      ];
    else if (path === org + "/repositories")
      response = [
        {
          id: "repo",
          owner: "codepulse",
          name: "checkout",
          default_branch: "main",
          github: { private: false },
        },
      ];
    else if (path === repo + "/github-automation") response = [delivery];
    else if (path === repo + "/github-automation/delivery") response = delivery;
    else if (path === repo + "/commits")
      response = url.searchParams.get("after")
        ? {
            items: [
              {
                ...commit,
                id: "second",
                message: "Rename billing task",
                sha: base,
              },
            ],
            next_cursor: null,
          }
        : { items: [commit], next_cursor: "next-page" };
    else if (path === repo + "/builds")
      response = {
        items: [
          {
            id: "build",
            external_run_id: "700",
            attempt: 1,
            status: "completed",
            conclusion: "success",
            commit_sha: head,
            started_at: now,
            test_import_state: "imported",
          },
        ],
        next_cursor: null,
      };
    else if (path === repo + "/pull-requests")
      response = { items: [pull], next_cursor: null };
    else if (path === repo + "/pull-requests/18")
      response = {
        ...pull,
        github_files: {
          state: "available",
          base_sha: base,
          head_sha: head,
          files: [
            {
              path: "checkout.py",
              kind: "modified",
              additions: 2,
              deletions: 1,
              patch: "+return process(order)",
              patch_state: "available",
            },
          ],
        },
      };
    else if (path === repo + "/analysis") {
      const values =
        route.request().method() === "GET"
          ? Object.fromEntries(url.searchParams)
          : body;
      expect(values).toEqual({ base_sha: base, head_sha: head });
      response = {
        status: "complete",
        issues: [],
        summary: { changed_files: 1, churn: 3 },
        created_at: now,
        files: [
          {
            path: "checkout.py",
            added_lines: 2,
            deleted_lines: 1,
            churn: 3,
            test_file: false,
            current: { status: "analyzed" },
            changed_functions: [{ id: "checkout#1", change: "modified" }],
            dependency_changes: { added: [], removed: [] },
          },
        ],
      };
    } else if (path === repo + "/test-recommendations") {
      expect(body).toEqual({
        base_sha: base,
        head_sha: head,
        budget_ms: 15000,
        mandatory_test_ids: [],
        critical_modules: ["checkout"],
      });
      response = {
        status: "ready",
        method: "deterministic_dependency_heuristic",
        budget_ms: 15000,
        estimated_selected_ms: 5000,
        estimated_suite_ms: 30000,
        mandatory_required_ms: 0,
        selected: [
          {
            test_id: "tests/test_checkout.py::test_card",
            name: "test_card",
            mandatory: false,
            failure_probability: null,
            affected_modules: ["checkout"],
            features: { estimated_duration_ms: 5000, observed_flaky: false },
          },
        ],
        unselected: [],
        omitted_count: 0,
        uncertainty: [],
        estimated_wider_budget_ms: null,
      };
    } else if (path === repo + "/predictions")
      response = { items: [prediction], next_cursor: null };
    else if (path === repo + "/predictions/pred") response = prediction;
    else if (path === org + "/models/model") response = { version: "ci-test" };
    else if (path === repo + "/predictions/pred/explanations")
      response = [
        {
          id: "expl",
          method: "tree_shap",
          result: {
            method: "tree_shap",
            scale: "raw_log_odds",
            factors: [
              { feature: "prior_builds_30d", value: 12, contribution: 0.3 },
            ],
            history: { failure_count: 3, build_count: 12 },
            uncertainty: { warnings: ["experimental_model"] },
            recommended_actions: ["Review previous workflow runs."],
          },
        },
      ];
    else if (path === org + "/notifications")
      response = {
        items: [
          {
            id: "notice",
            kind: "job_succeeded",
            payload: { kind: "model_training", job_id: "job" },
            created_at: now,
            read_at: readAt,
          },
        ],
        next_cursor: null,
      };
    else if (path === org + "/notifications/notice/read") {
      readAt = now;
      response = { read_at: now };
    } else if (path === org + "/models/training-jobs")
      response = { id: "job", status: "queued" };
    else if (path === api + "/health/ready")
      response = { status: "ok", database: "up" };
    else if (path === org + "/audit-events")
      response = [
        {
          event: "auth.login",
          occurred_at: now,
          user_id: "user",
          subject_id: null,
        },
      ];
    else if (path === org + "/jobs/job")
      response = {
        id: "job",
        status: "succeeded",
        error_code: null,
        result: { model_version: "ci-test" },
      };
    else if (path === org + "/models")
      response = { items: [], next_cursor: null };
    else if (path === org + "/models/active")
      response = {
        model_version: "ci-test",
        family: "xgboost",
        threshold: 0.12,
        validation: {
          rows: 120,
          pr_auc_ap: 0.52,
          brier: 0.18,
          recall: 0.5,
          calibration: [
            { bin: 0, mean_probability: 0.12, observed_rate: 0.15, count: 120 },
          ],
        },
        global_importance: null,
      };
    else
      return route.fulfill({
        status: 404,
        json: { detail: "Fixture has no matching endpoint" },
      });
    await route.fulfill({ json: response });
  });
  return calls;
}

test("navigates workspace tools, preserves commit context and acts on backend results", async ({
  page,
}) => {
  const calls = await fixtures(page);
  await page.goto("/dashboard");
  await expect(
    page.getByRole("heading", { name: "Developer dashboard" }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Imported build outcomes by date" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Commit history", exact: true }).click();
  await expect(page.getByText("Improve checkout")).toBeVisible();
  await page
    .getByRole("searchbox", { name: "Search commit history" })
    .fill("billing");
  await expect(page.getByText("No matches on this page")).toBeVisible();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByText("Rename billing task")).toBeVisible();
  await page.getByRole("link", { name: "Pull requests", exact: true }).click();
  await page.getByRole("link", { name: "#18 · Update checkout flow" }).click();
  await page.getByText("checkout.py · +2 −1").click();
  await expect(page.getByText("+return process(order)")).toBeVisible();
  await page.getByRole("link", { name: "Analyze source changes" }).click();
  await expect(page.getByLabel("Current commit SHA")).toHaveValue(head);
  await page.getByRole("button", { name: "Analyze source changes" }).click();
  await page.getByRole("button", { name: "checkout.py" }).click();
  await expect(page.getByText("checkout#1")).toBeVisible();
  await page.getByLabel("Load a previously saved comparison").check();
  await page.getByRole("button", { name: "Load saved analysis" }).click();
  await expect(
    page.getByRole("heading", { name: /Comparison result/ }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Test optimizer", exact: true }).click();
  await page.getByLabel("Previous commit SHA").fill(base);
  await page.getByLabel("Current commit SHA").fill(head);
  await page.getByLabel("Execution budget in seconds").fill("15");
  await page.getByLabel("Critical Python modules (optional)").fill("checkout");
  await page.getByRole("button", { name: "Generate recommendations" }).click();
  await expect(page.getByText("test_card", { exact: true })).toBeVisible();
  await expect(
    page.getByText(/deterministic dependency heuristic/),
  ).toBeVisible();
  await page.getByRole("link", { name: "Notifications", exact: true }).click();
  await page.getByRole("button", { name: "Mark as read" }).click();
  await expect(page.getByRole("button", { name: "Mark as read" })).toHaveCount(
    0,
  );
  await page.getByLabel("Unread only").check();
  await expect(page.getByText("No matching notifications")).toBeVisible();
  await page.getByLabel("Unread only").uncheck();
  await page.getByRole("link", { name: "View job" }).click();
  await expect(
    page.getByRole("heading", { name: "Model performance" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Background job" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Explainable AI", exact: true }).click();
  await page.getByRole("link", { name: "Inspect factors" }).click();
  const chart = page.getByRole("region", {
    name: "Signed feature attributions",
  });
  await expect(chart).toBeVisible();
  await expect(page.getByText(/17.0% failure probability/)).toBeVisible();
  expect(calls).toContain("GET " + repo + "/predictions/pred/explanations");
  expect(calls).toContain("GET " + org + "/jobs/job");
  expect(calls).toContain("PUT " + org + "/notifications/notice/read");
});

test("supports mobile navigation, theme persistence, and keyboard search", async ({
  page,
}) => {
  await fixtures(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: /Know what changes/ }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: /Switch to (dark|light) mode/ })
    .click();
  const theme = await page.locator("html").getAttribute("data-theme");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme!);
  await page.goto("/dashboard");
  await page.getByRole("button", { name: "Open sidebar" }).click();
  await expect(
    page.getByRole("navigation", { name: "Workspace" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("navigation", { name: "Workspace" }),
  ).toBeHidden();
  await page.keyboard.press("Control+k");
  await page
    .getByRole("searchbox", { name: "Search pages and repositories" })
    .fill("dependency");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Dependency graph" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Dependency graph", exact: true }),
  ).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > innerWidth,
  );
  expect(overflow).toBe(false);
});

test("requires sign-in for a deep link", async ({ page }) => {
  await page.route("**/api/v1/auth/refresh", (route) =>
    route.fulfill({ status: 401, json: { detail: "Session expired" } }),
  );
  await page.goto("/automation?org=team&repo=repo&delivery=delivery");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page).toHaveURL(/\/login\?next=/);
  const url = new URL(page.url());
  expect(url.pathname).toBe("/login");
  expect(url.searchParams.get("next")).toBe(
    "/automation?org=team&repo=repo&delivery=delivery",
  );
});

test("renders an imported commit subject as text", async ({ page }) => {
  await fixtures(page);
  const subject = "<em>Literal markup from a commit</em>";
  await page.route(
    (url) => url.pathname === repo + "/commits",
    (route) =>
      route.fulfill({
        json: { items: [{ ...commit, message: subject }], next_cursor: null },
      }),
  );
  await page.goto("/commits");
  await expect(page.getByText(subject, { exact: true })).toBeVisible();
  await expect(
    page.locator("em").filter({ hasText: "Literal markup from a commit" }),
  ).toHaveCount(0);
});

test("opens every workspace page from the desktop sidebar", async ({
  page,
}) => {
  await fixtures(page);
  await page.goto("/dashboard");
  const sidebar = page.getByRole("navigation", { name: "Workspace" });
  const pages = [
    ["/onboarding", "Connect a repository"],
    ["/dashboard", "Developer dashboard"],
    ["/repositories", "codepulse/checkout"],
    ["/commits", "Commit history"],
    ["/pull-requests", "Pull request analysis"],
    ["/automation", "GitHub automation"],
    ["/source", "Source code analysis"],
    ["/risk", "Software risk prediction"],
    ["/dependencies", "Dependency graph"],
    ["/test-optimizer", "Intelligent test optimizer"],
    ["/explainability", "Explainable AI"],
    ["/releases", "Release risk assessment"],
    ["/diagnosis", "Failure diagnosis"],
    ["/models", "Model performance"],
    ["/notifications", "Notifications"],
    ["/profile", "Profile"],
    ["/organizations", "Organizations"],
    ["/admin", "Administration"],
  ];
  for (const [route, title] of pages) {
    await sidebar.locator(`a[href="${route}"], a[href^="${route}?"]`).click();
    expect(new URL(page.url()).pathname).toBe(route);
    await expect(
      page.getByRole("heading", { name: title, exact: true }),
    ).toBeVisible();
  }
  await page.goto("/settings");
  await expect(
    page.getByRole("heading", { name: "Profile", exact: true }),
  ).toBeVisible();
  await page.goto("/unknown-page");
  await expect(page.getByText("Page not found")).toBeVisible();
  await page.getByRole("link", { name: "Back to dashboard" }).click();
  await expect(
    page.getByRole("heading", { name: "Developer dashboard" }),
  ).toBeVisible();
});

test("uses public navigation to reach capabilities and authentication", async ({
  page,
}) => {
  await page.route("**/api/v1/auth/refresh", (route) =>
    route.fulfill({ status: 401, json: { detail: "Missing session" } }),
  );
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Public navigation" });
  await nav.getByRole("link", { name: "Capabilities" }).click();
  await expect(page).toHaveURL(/#capabilities$/);
  await nav.getByRole("link", { name: "Get started" }).click();
  await expect(
    page.getByRole("heading", { name: "Create an account" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});

test("filters builds and pull requests and exposes the corresponding detail links", async ({
  page,
}) => {
  await fixtures(page);
  await page.route(
    (url) => url.pathname === repo + "/builds",
    (route) =>
      route.fulfill({
        json: {
          items: ["success", "failure"].map((conclusion, index) => ({
            id: `build-${index}`,
            external_run_id: String(700 + index),
            attempt: 1,
            conclusion,
            status: "completed",
            commit_sha: head,
            started_at: now,
          })),
          next_cursor: null,
        },
      }),
  );
  await page.goto("/repositories");
  await page
    .getByRole("combobox", { name: "Build outcome", exact: true })
    .selectOption("failure");
  const builds = page.getByRole("table", { name: "Build history" });
  await expect(builds.getByText("701 · 1")).toBeVisible();
  await expect(builds.getByText("700 · 1")).toHaveCount(0);
  await expect(
    builds.getByRole("link", { name: "Investigate" }),
  ).toHaveAttribute("href", /build=build-1/);
  await page.getByRole("link", { name: "Pull requests", exact: true }).click();
  await page.getByLabel("Pull request state").selectOption("open");
  await expect(
    page.getByText("No matching imported pull requests"),
  ).toBeVisible();
  await page.getByLabel("Pull request state").selectOption("merged");
  await page.getByRole("link", { name: "#18 · Update checkout flow" }).click();
  await expect(
    page.getByRole("link", { name: "Analyze source changes" }),
  ).toHaveAttribute("href", /base=/);
});

test("requires confirmation to queue training and supports service and job refresh", async ({
  page,
}) => {
  const calls = await fixtures(page);
  await page.goto("/models");
  await page.getByRole("button", { name: "Train candidate" }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  expect(calls).not.toContain("POST " + org + "/models/training-jobs");
  await page.getByRole("button", { name: "Train candidate" }).click();
  await page.getByRole("button", { name: "Queue training" }).click();
  await expect(
    page.getByRole("heading", { name: "Background job" }),
  ).toBeVisible();
  await expect
    .poll(
      () => calls.filter((item) => item === "GET " + org + "/jobs/job").length,
    )
    .toBe(1);
  await page.getByRole("button", { name: "Refresh job" }).click();
  await expect
    .poll(
      () => calls.filter((item) => item === "GET " + org + "/jobs/job").length,
    )
    .toBe(2);
  await page.getByRole("link", { name: "Administration", exact: true }).click();
  await expect(page.getByText("auth.login")).toBeVisible();
  await page.getByRole("button", { name: "Check services" }).click();
  await expect
    .poll(
      () =>
        calls.filter((item) => item === "GET " + api + "/health/ready").length,
    )
    .toBe(2);
});

test("automatically refreshes an active training job and the candidate registry", async ({
  page,
}) => {
  const calls = await fixtures(page);
  let polls = 0;
  let complete = false;
  const registryRequests = () =>
    calls.filter((item) => item === "GET " + org + "/models").length;
  await page.route("**/api/v1/organizations/team/jobs/job", (route) => {
    polls += 1;
    return route.fulfill({
      json: {
        id: "job",
        status: complete ? "succeeded" : "running",
        error_code: null,
        result: complete ? { model_version: "ci-background-test" } : null,
      },
    });
  });
  await page.goto("/models?job=job");
  await expect(page.getByText("running", { exact: true })).toBeVisible();
  await expect(page.getByText("No registered model versions")).toBeVisible();
  const pollsWhileRunning = polls;
  const registryWhileRunning = registryRequests();
  complete = true;
  await expect(
    page.getByText("ci-background-test", { exact: true }),
  ).toBeVisible();
  await expect.poll(registryRequests).toBeGreaterThan(registryWhileRunning);
  expect(polls).toBeGreaterThan(pollsWhileRunning);
});

test("opens an advisory report and displays scoped GitHub results", async ({
  page,
}) => {
  const calls = await fixtures(page);
  await page.goto("/automation?org=team&repo=repo");
  await page.getByRole("link", { name: /Pull request #18/ }).click();
  await expect(page).toHaveURL(/delivery=delivery/);
  await expect(page.getByText("GitHub check run #42")).toBeVisible();
  await expect(
    page.getByText("Affected modules: tests.test_checkout"),
  ).toBeVisible();
  await expect(page.getByText("Estimated 1250 ms of 2000 ms.")).toBeVisible();
  await expect(
    page.getByText("no verified prior build outcome in window"),
  ).toBeVisible();
  expect(calls).toContain("GET " + repo + "/github-automation/delivery");
  await page.getByRole("link", { name: "All deliveries" }).click();
  await expect(
    page.getByRole("link", { name: /Pull request #18/ }),
  ).toBeVisible();
});

test("shows loading, recoverable errors, and an empty commit page", async ({
  page,
}) => {
  await fixtures(page);
  let continueFirst = () => {};
  const blocked = new Promise<void>((resolve) => {
    continueFirst = resolve;
  });
  let attempts = 0;
  await page.route("**/commits?*", async (route) => {
    if (++attempts === 1) {
      await blocked;
      await route.fulfill({
        status: 503,
        json: { detail: "Commit inventory temporarily unavailable." },
      });
    } else {
      await route.fulfill({ json: { items: [], next_cursor: null } });
    }
  });
  await page.goto("/commits");
  await expect(
    page.getByRole("status", { name: "Loading data" }),
  ).toBeVisible();
  continueFirst();
  await expect(page.getByRole("alert")).toContainText(
    "Commit inventory temporarily unavailable.",
  );
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("No commits imported")).toBeVisible();
});

test("separates unlabeled model telemetry from verified metrics and requires approval", async ({
  page,
}) => {
  await fixtures(page);
  let approved = false;
  await page.route(
    (url) => url.pathname === org + "/models",
    (route) =>
      route.fulfill({
        json: {
          items: [
            {
              id: "candidate",
              model_name: "ci_build_failure",
              version: "ci-tested",
              artifact_digest: "fixture",
              registry_info: {
                run_id: "fixture-run",
                registered_version: "1",
                dataset_manifest_sha256: "fixture",
                feature_schema_version: "codepulse-features/1.0",
                validation: { eligible: true, rules: {} },
              },
            },
          ],
          next_cursor: null,
        },
      }),
  );
  await page.route("**/mlops/monitoring?*", (route) =>
    route.fulfill({
      json: {
        model_version: "ci-tested",
        schema_version: "codepulse-features/1.0",
        as_of: now,
        capped: false,
        prediction_statistics: {
          count: 2,
          mean_probability: 0.15,
          distribution: [0, 2, 0, 0, 0, 0, 0, 0, 0, 0],
          latency_samples: 2,
          latency_p50_ms: 1,
          latency_p95_ms: 2,
        },
        feature_drift: [
          {
            feature: "prior_builds_30d",
            status: "insufficient_samples",
            psi: null,
            sample_count: 2,
          },
        ],
        verified_performance: {
          status: "awaiting_verified_outcomes",
          verified_outcomes: 0,
          awaiting_or_unmatched: 2,
          metrics: null,
        },
      },
    }),
  );
  const deployment = {
    action: "promote",
    model_version_id: "candidate",
    generation: 1,
    reason: "Approved from test UI",
    created_at: now,
  };
  await page.route("**/mlops/deployments", (route) =>
    route.fulfill({ json: approved ? [deployment] : [] }),
  );
  await page.route("**/mlops/deployments/promote", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      model_version_id: "candidate",
      expected_generation: 0,
      reason: deployment.reason,
    });
    approved = true;
    return route.fulfill({ status: 201, json: deployment });
  });
  await page.goto("/models");
  await expect(
    page.getByRole("heading", { name: /Prediction statistics/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Predicted probability distribution" }),
  ).toBeVisible();
  await expect(
    page.getByText("Measured performance is unavailable"),
  ).toBeVisible();
  await expect(
    page.getByText("0 verified · 2 awaiting or unmatched"),
  ).toBeVisible();
  await page.getByLabel("Target model").selectOption("candidate");
  await page.getByLabel("Approval reason").fill(deployment.reason);
  await page.getByRole("button", { name: "Review deployment change" }).click();
  expect(approved).toBe(false);
  await page.getByRole("button", { name: "Approve change" }).click();
  await expect(page.getByText(deployment.reason)).toBeVisible();
  expect(approved).toBe(true);
});
