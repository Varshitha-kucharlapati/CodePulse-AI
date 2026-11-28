import { expect, test } from "@playwright/test";

test("renders the API probability and signed model attributions", async ({
  page,
}) => {
  const root = "/api/v1/organizations/team/repositories";
  const sha = "a".repeat(40);
  const response = {
    failure_probability: 0.061280854646098094,
    threshold: 0.13668432578422138,
    model_version: "ci-fixture",
    commit_sha: sha,
    prediction_at: "2026-01-01T12:00:00Z",
    explanation: {
      method: "tree_shap",
      scale: "raw_log_odds",
      baseline: -1,
      raw_output: -1.1,
      major_factors: ["prior_build_failure_rate_30d", "prior_builds_30d"],
      factors: [
        {
          feature: "prior_build_failure_rate_30d",
          kind: "rate",
          value: 0,
          contribution: -0.3,
        },
        {
          feature: "prior_builds_30d",
          kind: "count",
          value: 1,
          contribution: 0.2,
        },
      ],
      history: {
        window_days: 30,
        build_count: 1,
        failure_count: 0,
        failure_rate: 0,
        recent_attempts: [],
      },
      uncertainty: {
        warnings: ["limited_build_history"],
        validation_rows: 35,
        validation_ece: 0.1647,
      },
      recommended_actions: ["Run standard CI checks."],
    },
    global_importance: {
      sample_count: 710,
      features: [
        { feature: "prior_builds_30d", mean_absolute_contribution: 0.8944 },
      ],
    },
  };
  const replies: Record<string, unknown> = {
    "/api/v1/auth/refresh": { access_token: "fixture", user_id: "tester" },
    "/api/v1/users/me": { id: "tester", display_name: "Test" },
    "/api/v1/auth/options": { github: false },
    "/api/v1/organizations": [
      { id: "team", name: "Fixture", role: "developer" },
    ],
    [root]: [{ id: "repo", owner: "fixture", name: "example" }],
  };
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === root + "/repo/predictions/ci-failure") {
      expect(route.request().postDataJSON()).toEqual({ commit_sha: sha });
      await route.fulfill({ json: response });
    } else {
      await route.fulfill({ json: replies[path] ?? {} });
    }
  });
  await page.goto("/organizations");
  await page.getByText("CI risk analysis", { exact: true }).click();
  await page.getByLabel("Commit SHA", { exact: true }).fill(sha);
  await page.getByRole("button", { name: "Analyze CI risk" }).click();
  const result = page.getByRole("region", { name: "CI risk result" });
  await expect(result).toContainText("6.13%");
  await expect(result).toContainText("ci-fixture");
  await expect(result.locator("time")).toHaveAttribute(
    "datetime",
    response.prediction_at,
  );
  await expect(result.getByText("0.2000", { exact: true })).toBeVisible();
  await expect(result.getByText("-0.3000", { exact: true })).toBeVisible();
  await expect(result).toContainText("Fewer than 10 verified prior builds");
  await result.getByText("Global feature importance", { exact: true }).click();
  await expect(result).toContainText("710 training attempts");
});
