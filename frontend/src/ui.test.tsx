import {
  act,
  cleanup,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./auth";
import { Confirm, DataTable, useCursor, useResource } from "./ui";

vi.mock("./auth", () => ({ api: vi.fn() }));
const request = vi.mocked(api);

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

describe("DataTable", () => {
  const rows = [
    { id: "b", name: "Build 10", score: 10 },
    { id: "a", name: "Build 2", score: 2 },
  ];

  it("sorts numerically, announces sort direction, filters and paginates", async () => {
    const user = userEvent.setup();
    const next = vi.fn();
    render(
      <DataTable
        rows={rows}
        columns={[
          { title: "Name", render: (row) => row.name },
          {
            title: "Score",
            render: (row) => row.score,
            sort: (row) => row.score,
          },
        ]}
        caption="Test builds"
        empty="No builds"
        search={(row) => row.name}
        cursor="next"
        next={next}
      />,
    );
    const score = screen.getByRole("button", { name: "Score" });
    await user.click(score);
    expect(
      screen
        .getByRole("columnheader", { name: "Score" })
        .getAttribute("aria-sort"),
    ).toBe("ascending");
    expect(
      within(screen.getAllByRole("row")[1]).getByText("Build 2"),
    ).toBeTruthy();
    await user.click(score);
    expect(
      within(screen.getAllByRole("row")[1]).getByText("Build 10"),
    ).toBeTruthy();
    const search = screen.getByRole("searchbox");
    await user.type(search, "not present");
    expect(screen.getByText("No matches on this page")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(next).toHaveBeenCalledOnce();
    expect(
      (screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("distinguishes an empty list from a search miss", () => {
    render(
      <DataTable
        rows={[]}
        columns={[]}
        caption="Test builds"
        empty="No builds"
      />,
    );
    expect(screen.getByText("No builds")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

it("blocks duplicate confirmation in flight and permits retry after failure", async () => {
  const user = userEvent.setup();
  const operation = deferred<void>();
  const approve = vi
    .fn()
    .mockRejectedValueOnce(new Error("Permission changed"))
    .mockReturnValueOnce(operation.promise);
  function Harness() {
    const [shown, setShown] = useState(true);
    return (
      <Confirm
        open={shown}
        onOpenChange={setShown}
        title="Apply change"
        description="Update the candidate"
        actionLabel="Approve"
        onConfirm={approve}
      />
    );
  }
  render(<Harness />);
  await user.click(screen.getByRole("button", { name: "Approve" }));
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "Permission changed",
  );
  await user.click(screen.getByRole("button", { name: "Approve" }));
  const working = screen.getByRole("button", {
    name: "Working…",
  }) as HTMLButtonElement;
  expect(working.disabled).toBe(true);
  await user.click(working);
  expect(approve).toHaveBeenCalledTimes(2);
  await act(async () => operation.resolve());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("ignores stale responses after scope changes and recovers from a failed request", async () => {
  const old = deferred<string>();
  request
    .mockReturnValueOnce(old.promise)
    .mockRejectedValueOnce(new Error("Temporarily unavailable"))
    .mockResolvedValueOnce("latest");
  const { result, rerender } = renderHook(
    ({ path }) => useResource<string>(path),
    { initialProps: { path: "/org-a" } },
  );
  expect(result.current.loading).toBe(true);
  rerender({ path: "/org-b" });
  await waitFor(() =>
    expect(result.current.error).toBe("Temporarily unavailable"),
  );
  await act(async () => old.resolve("stale tenant response"));
  expect(result.current.error).toBe("Temporarily unavailable");
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.data).toBe("latest"));
});

it("preserves encoded cursor paths while moving between pages", () => {
  const { result } = renderHook(() => useCursor("/events"));
  expect(result.current.previous).toBeUndefined();
  act(() => result.current.next("next/+"));
  expect(
    new URL(result.current.url, "http://localhost").searchParams.get("after"),
  ).toBe("next/+");
  act(() => result.current.previous?.());
  expect(result.current.url).toBe("/events?limit=25");
});
