export type Profile = {
  id: string;
  email: string;
  display_name: string;
  github_connected: boolean;
};

export type Role =
  | "developer"
  | "qa_engineer"
  | "engineering_manager"
  | "administrator";
export const roles: Record<Role, string> = {
  developer: "Developer",
  qa_engineer: "QA engineer",
  engineering_manager: "Engineering manager",
  administrator: "Administrator",
};

type TokenResponse = { access_token: string; user_id: string };
let accessToken: string | null = null;
let subject: string | null = null;
const authChannel =
  typeof BroadcastChannel === "undefined"
    ? null
    : new BroadcastChannel("codepulse-auth");

function clearAccess() {
  accessToken = null;
  subject = null;
}

authChannel?.addEventListener("message", () => {
  clearAccess();
  window.dispatchEvent(new Event("codepulse-session-expired"));
});
let pendingRefresh: Promise<boolean> | null = null;

class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      typeof body?.detail === "string"
        ? body.detail
        : typeof body?.detail?.code === "string"
          ? body.detail.code.replaceAll("_", " ") + "."
          : typeof body?.reason === "string"
            ? body.reason.replaceAll("_", " ") + "."
            : typeof body?.error?.message === "string"
              ? body.error.message
              : "Check your input and try again.",
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

function lock<T>(action: () => Promise<T>): Promise<T> {
  return navigator.locks
    ? navigator.locks.request("codepulse-auth", action)
    : action();
}

export function refresh(): Promise<boolean> {
  pendingRefresh ??= lock(async () => {
    const response = await fetch("/api/v1/auth/refresh", { method: "POST" });
    if (response.status === 401) {
      clearAccess();
      return false;
    }
    const token = await json<TokenResponse>(response);
    if (subject && subject !== token.user_id) {
      clearAccess();
      return false;
    }
    accessToken = token.access_token;
    subject = token.user_id;
    return true;
  }).finally(() => {
    pendingRefresh = null;
  });
  return pendingRefresh;
}

export async function authenticate(mode: "login" | "register", values: object) {
  return lock(async () => {
    const response = await fetch(`/api/v1/auth/${mode}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(values),
    });
    const token = await json<TokenResponse>(response);
    accessToken = token.access_token;
    subject = token.user_id;
    authChannel?.postMessage("account-changed");
  });
}

export async function logout() {
  return lock(async () => {
    await json(
      await fetch("/api/v1/auth/logout", {
        method: "POST",
        headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      }),
    );
    clearAccess();
    authChannel?.postMessage("signed-out");
  });
}

export async function api<T>(
  path: string,
  method = "GET",
  body?: object,
): Promise<T> {
  const expectedSubject = subject;
  const send = () =>
    fetch(`/api/v1${path}`, {
      method,
      headers: {
        ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  const response = await send();
  if (
    response.status === 401 &&
    (!expectedSubject || expectedSubject === subject) &&
    (await refresh()) &&
    (!expectedSubject || expectedSubject === subject)
  ) {
    const retried = await send();
    if (retried.status === 401)
      window.dispatchEvent(new Event("codepulse-session-expired"));
    return json(retried);
  }
  if (response.status === 401)
    window.dispatchEvent(new Event("codepulse-session-expired"));
  return json(response);
}
