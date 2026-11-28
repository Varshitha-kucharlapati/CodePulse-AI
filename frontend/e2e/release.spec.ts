import { expect, test } from "@playwright/test";

test("shows release evidence without presenting a ranked cause as confirmed", async ({
  page,
}) => {
  const root = "/api/v1/organizations/team/repositories";
  const current = "a".repeat(40);
  const previous = "b".repeat(40);
  const basic = {
    reasons: ["test_results_incomplete"],
    prediction: { reason: "no_verified_prior_build_outcome" },
    coverage: null,
    structure: null,
    structure_issue: "source_not_configured",
    test_summary: {
      successes: 0,
      failures: 1,
      executed_tests: 1,
      failed_tests: 1,
    },
    builds: [],
    historical_similar_failures: [],
    recommended_actions: ["Request manual release approval."],
    diagnosis_status: "hypotheses_only",
  };
  const replies: Record<string, unknown> = {
    "/api/v1/auth/refresh": { access_token: "fixture", user_id: "tester" },
    "/api/v1/users/me": { id: "tester", display_name: "Test" },
    "/api/v1/auth/options": { github: false },
    "/api/v1/organizations": [
      { id: "team", name: "Fixture", role: "developer" },
    ],
    [root]: [{ id: "repo", owner: "fixture", name: "example" }],
    [root + "/repo/release-risk"]: {
      threshold_validation: {
        status: "historically_evaluated",
        ordered_observed_failure_rates: false,
      },
      comparison: {
        failure_probability_delta: null,
        failed_test_record_delta: null,
        affected_module_delta: null,
      },
      current: {
        ...basic,
        commit_sha: current,
        category: "high",
        root_cause_hypotheses: [
          {
            kind: "changed_module",
            subject: "worker",
            evidence_score: 5,
            evidence: [
              { signal: "stack_frame:worker.py:8:run", source_id: "log" },
            ],
          },
        ],
      },
      previous: {
        ...basic,
        commit_sha: previous,
        category: "insufficient_evidence",
        root_cause_hypotheses: [],
      },
    },
  };
  await page.route("**/api/**", (route) =>
    route.fulfill({
      json: replies[new URL(route.request().url()).pathname] ?? {},
    }),
  );
  await page.goto("/organizations");
  await page.getByText("Release risk and diagnosis", { exact: true }).click();
  await page.getByLabel("Current release SHA", { exact: true }).fill(current);
  await page.getByLabel("Previous release SHA", { exact: true }).fill(previous);
  await page.getByRole("button", { name: "Compare releases" }).click();
  await expect(
    page.getByText(/Observed failure rates did not increase/),
  ).toBeVisible();
  const result = page.getByRole("region", { name: "Current release" });
  await expect(result).toContainText(
    "Ranked hypotheses require investigation and confirmation",
  );
  await expect(result).toContainText("worker");
  await expect(
    page.getByRole("region", { name: "Previous release" }),
  ).toContainText("insufficient evidence");
});
