import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

const password = "a test password with 27 chars";

async function register(page: Page, email: string, name: string) {
  await page.goto("/register");
  await page.getByLabel("Display name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Profile" })).toBeVisible();
}

test("registration, profile, session restore, login and logout", async ({
  page,
}) => {
  const email = `browser-${randomUUID()}@example.com`;
  await page.goto("/profile");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await register(page, email, "Browser user");
  await page.getByLabel("Display name").fill("Updated user");
  await page.getByRole("button", { name: "Save profile" }).click();
  await expect(page.getByText("Profile saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Display name")).toHaveValue("Updated user");
  const cookies = await page.context().cookies();
  expect(
    cookies.find((cookie) => cookie.name === "codepulse_refresh")?.httpOnly,
  ).toBe(true);
  expect(
    await page.evaluate(() => localStorage.length + sessionStorage.length),
  ).toBe(0);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("incorrect");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid email or password");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByLabel("Display name")).toHaveValue("Updated user");
});

test("administrator manages membership and the member sees only assigned organizations", async ({
  page,
  browser,
  baseURL,
}) => {
  const memberContext = await browser.newContext({ baseURL });
  try {
    const member = await memberContext.newPage();
    const suffix = randomUUID();
    await register(member, `member-${suffix}@example.com`, "QA member");
    const memberId = (await member.locator("code").textContent())!.trim();
    await member.getByRole("link", { name: "Organizations" }).click();
    await expect(
      member.getByRole("heading", { name: "Organizations", exact: true }),
    ).toBeVisible();
    await expect(
      member.getByLabel("Organization", { exact: true }),
    ).toHaveCount(0);

    await register(page, `admin-${suffix}@example.com`, "Org administrator");
    await page.getByRole("link", { name: "Organizations" }).click();
    await page.getByLabel("Organization name").fill("Browser team");
    await page.getByLabel("Organization slug").fill(`browser-${suffix}`);
    await page.getByRole("button", { name: "Create organization" }).click();
    await page.getByLabel("Account ID").fill(memberId);
    await page
      .getByRole("combobox", { name: "Role", exact: true })
      .selectOption("qa_engineer");
    await page.getByRole("button", { name: "Save member role" }).click();
    const entry = page.getByRole("listitem").filter({ hasText: "QA member" });
    await expect(entry).toContainText("QA engineer");
    await member.reload();
    await expect(
      member.getByRole("heading", { name: "Browser team" }),
    ).toBeVisible();
    await expect(member.getByRole("heading", { name: "Members" })).toHaveCount(
      0,
    );

    await entry.getByRole("button", { name: "Remove" }).click();
    await page
      .getByRole("button", { name: "Remove member", exact: true })
      .click();
    await expect(entry).toHaveCount(0);
    await member.reload();
    await expect(
      member.getByRole("heading", { name: "Browser team" }),
    ).toHaveCount(0);
  } finally {
    await memberContext.close();
  }
});

test("password change rejects incorrect credentials and revokes the previous browser session", async ({
  page,
}) => {
  const email = `password-${randomUUID()}@example.com`;
  const nextPassword = "a different verified password";
  await register(page, email, "Password change QA");
  await page.getByLabel("Current password").fill("incorrect");
  await page.getByLabel("New password").fill(nextPassword);
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("alert")).toHaveText(
    "Current password is incorrect",
  );
  await page.getByLabel("Current password").fill(password);
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid email or password");
  await page.getByLabel("Password", { exact: true }).fill(nextPassword);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Profile" })).toBeVisible();
});

test("administrator connects a GitHub repository and sees sync gaps", async ({
  page,
}) => {
  const suffix = randomUUID();
  await register(
    page,
    `github-ui-${suffix}@example.com`,
    "GitHub administrator",
  );
  await page.getByRole("link", { name: "Organizations" }).click();
  await page.getByLabel("Organization name").fill("GitHub browser team");
  await page.getByLabel("Organization slug").fill(`github-browser-${suffix}`);
  await page.getByRole("button", { name: "Create organization" }).click();

  await page.route("**/github/repositories", async (route) => {
    expect(route.request().postDataJSON()).toEqual({
      owner: "actions",
      name: "hello-world-javascript-action",
      installation_id: null,
    });
    await route.fulfill({
      status: 201,
      json: {
        id: suffix,
        owner: "actions",
        name: "hello-world-javascript-action",
        github: { private: false },
      },
    });
  });
  const jobId = randomUUID();
  await page.route("**/github/repositories/*/sync", (route) =>
    route.fulfill({
      status: 202,
      json: { id: jobId, status: "queued", result: null, error_code: null },
    }),
  );
  await page.route("**/jobs/" + jobId, (route) =>
    route.fulfill({
      json: {
        id: jobId,
        status: "succeeded",
        error_code: null,
        result: {
          status: "partial",
          counts: { branches: 12, workflow_attempts: 5 },
          issues: { "tests:no_artifacts": 5 },
          retry_after: null,
        },
      },
    }),
  );
  await page
    .getByLabel("GitHub repository", { exact: true })
    .fill("actions/hello-world-javascript-action");
  await page.getByRole("button", { name: "Connect GitHub repository" }).click();
  await page.getByRole("button", { name: "Sync GitHub" }).click();
  await expect(page.getByText("GitHub sync saved with gaps.")).toBeVisible();
  await expect(page.getByText("Branches: 12", { exact: false })).toBeVisible();
  await page.getByText("Import gaps").click();
  await expect(page.getByText("tests — no artifacts (5)")).toBeVisible();
});
