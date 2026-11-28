import { expect, test } from "@playwright/test";

test("explore a dependency neighborhood and switch revisions", async ({
  page,
}) => {
  const root = "/api/v1/organizations/team/repositories";
  const head = {
    nodes: [
      { id: "client", kind: "module" },
      { id: "core", kind: "module" },
    ],
    edges: [
      {
        source: "client",
        target: "core",
        relation: "imports",
        confidence: "confirmed",
      },
    ],
    changed: ["core"],
    affected: [{ module: "core", distance: 0, impact_score: 1 }],
    tests_by_module: { core: [] },
    associated_tests: [],
    circular_groups: [],
    unresolved: [],
    gaps: [],
  };
  const replies: Record<string, unknown> = {
    "/api/v1/auth/refresh": { access_token: "fixture", user_id: "tester" },
    "/api/v1/users/me": { id: "tester", display_name: "Test" },
    "/api/v1/auth/options": { github: false },
    "/api/v1/organizations": [
      { id: "team", name: "Fixture", role: "developer" },
    ],
    [root]: [{ id: "repo", owner: "fixture", name: "example" }],
    [root + "/repo/analysis/dependency-graph"]: {
      head,
      base: { ...head, changed: ["client"] },
    },
  };
  await page.route("**/api/**", (route) =>
    route.fulfill({
      json: replies[new URL(route.request().url()).pathname] ?? {},
    }),
  );
  await page.goto("/organizations");
  await page.getByText("Change impact", { exact: true }).click();
  await page.getByLabel("Previous commit SHA").fill("a".repeat(40));
  await page.getByLabel("Current commit SHA").fill("b".repeat(40));
  await page.getByRole("button", { name: "Analyze dependencies" }).click();
  await expect(page.getByLabel("Explore node")).toHaveValue("core");
  await page.getByRole("button", { name: "client", exact: true }).click();
  await expect(page.getByLabel("Explore node")).toHaveValue("client");
  await page.getByLabel("Revision").selectOption("base");
  await expect(page.getByLabel("Explore node")).toHaveValue("client");
  await expect(page.getByRole("table")).toContainText("Impact estimate");
});
