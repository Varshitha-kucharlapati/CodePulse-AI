import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { AccountPage } from "./account";
import { api, authenticate } from "./auth";
import { ConnectGitHub } from "./github";

vi.mock("./auth", () => ({ api: vi.fn(), authenticate: vi.fn(), roles: {} }));
const request = vi.mocked(api);
const credentials = vi.mocked(authenticate);

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("rejects a malformed repository and submits a validated pair", async () => {
  const user = userEvent.setup();
  const connected = vi.fn();
  const repository = { id: "repo", owner: "team", name: "repo" };
  request.mockResolvedValue(repository);
  render(<ConnectGitHub prefix="/organizations/team" connected={connected} />);
  const input = screen.getByRole("textbox", { name: "GitHub repository" });
  await user.type(input, "team/repo/not-a-repository");
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "Enter a GitHub repository as owner/name.",
  );
  expect(request).not.toHaveBeenCalled();
  await user.clear(input);
  await user.type(input, "team/repo");
  await user.type(
    screen.getByRole("textbox", { name: /installation ID/ }),
    "123",
  );
  await user.click(
    screen.getByRole("button", { name: "Connect GitHub repository" }),
  );
  expect(request).toHaveBeenCalledWith(
    "/organizations/team/github/repositories",
    "POST",
    {
      owner: "team",
      name: "repo",
      installation_id: "123",
    },
  );
  expect(connected).toHaveBeenCalledExactlyOnceWith(repository);
});

it("shows credential failures and loads the profile after successful login", async () => {
  const user = userEvent.setup();
  const signedIn = vi.fn();
  const profile = {
    id: "user",
    email: "qa@example.com",
    display_name: "QA",
    github_connected: false,
  };
  credentials
    .mockRejectedValueOnce(new Error("Invalid email or password"))
    .mockResolvedValueOnce(undefined);
  request.mockResolvedValue(profile);
  render(<AccountPage register={false} github={false} signedIn={signedIn} />);
  await user.type(screen.getByLabelText("Email"), profile.email);
  await user.type(screen.getByLabelText("Password"), "incorrect");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "Invalid email or password",
  );
  expect(signedIn).not.toHaveBeenCalled();
  await user.clear(screen.getByLabelText("Password"));
  await user.type(screen.getByLabelText("Password"), "correct-now");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  expect(credentials).toHaveBeenLastCalledWith("login", {
    email: profile.email,
    password: "correct-now",
  });
  expect(request).toHaveBeenCalledWith("/auth/me");
  expect(signedIn).toHaveBeenCalledExactlyOnceWith(profile);
});
