import {
  ArrowDownUp,
  ArrowLeft,
  ArrowRight,
  CircleAlert,
  Inbox,
  Search,
} from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "./auth";
import { Button } from "./components/ui/button";
import { Modal } from "./components/ui/dialog";

export const human = (value: string) => value.replaceAll("_", " ");
export const date = (value: string | null | undefined) =>
  value
    ? new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(new Date(value))
    : "Unavailable";
export const pct = (value: number | null | undefined) =>
  value == null ? "Unavailable" : `${(value * 100).toFixed(1)}%`;
export const message = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "The request could not be completed.";

export function useResource<T>(path: string | null) {
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const key = path ? `${path}:${version}` : null;
  const [state, setState] = useState<{
    key: string;
    data?: T;
    error?: string;
  }>();
  useEffect(() => {
    if (!key || !path) return;
    let live = true;
    void api<T>(path).then(
      (data) => {
        if (live) setState({ key, data });
      },
      (error) => {
        if (live) setState({ key, error: message(error) });
      },
    );
    return () => {
      live = false;
    };
  }, [key, path]);
  return {
    ...(state?.key === key ? state : {}),
    loading: Boolean(key && state?.key !== key),
    reload,
  };
}

export function Skeleton() {
  return (
    <div className="panel grid gap-4" role="status" aria-label="Loading data">
      <span className="skeleton h-5 w-1/3" />
      <span className="skeleton h-9 w-full" />
      <span className="skeleton h-9 w-4/5" />
    </div>
  );
}

export function Empty({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <Inbox size={22} aria-hidden />
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function Notice({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <div role="alert" className="notice">
      <CircleAlert size={16} />
      <span>{text}</span>
      {retry && (
        <Button variant="outline" onClick={retry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function Badge({ value }: { value: string }) {
  const tone = /fail|error|high/.test(value)
    ? "danger"
    : /success|pass|complete|read|low|merged/.test(value) &&
        !/unread|incomplete/.test(value)
      ? "good"
      : /pending|partial|queued|moderate|unread|running/.test(value)
        ? "warn"
        : "neutral";
  return (
    <span className={`badge badge-${tone}`}>
      <i aria-hidden />
      {human(value)}
    </span>
  );
}

export function Confirm({
  open,
  onOpenChange,
  title,
  description,
  actionLabel,
  onConfirm,
  destructive = true,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  actionLabel: string;
  onConfirm: () => Promise<void>;
  destructive?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  function change(next: boolean) {
    if (!busy) {
      setError("");
      onOpenChange(next);
    }
  }
  return (
    <Modal
      open={open}
      onOpenChange={change}
      title={title}
      description={description}
    >
      {error && <Notice text={error} />}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={() => change(false)} disabled={busy}>
          Cancel
        </Button>
        <Button
          variant={destructive ? "destructive" : "default"}
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              await onConfirm();
              onOpenChange(false);
            } catch (err) {
              setError(message(err));
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? "Working…" : actionLabel}
        </Button>
      </div>
    </Modal>
  );
}

export type Page<T> = { items: T[]; next_cursor: string | null };
export type Column<T> = {
  title: string;
  render: (row: T) => ReactNode;
  sort?: (row: T) => string | number;
};

export function DataTable<T extends { id: string }>({
  rows,
  columns,
  search,
  caption,
  empty,
  cursor,
  next,
  previous,
  filter,
}: {
  rows: T[];
  columns: Column<T>[];
  search?: (row: T) => string;
  caption: string;
  empty: string;
  cursor?: string | null;
  next?: () => void;
  previous?: () => void;
  filter?: ReactNode;
}) {
  const [keyword, setKeyword] = useState("");
  const [sort, setSort] = useState<{ index: number; ascending: boolean }>();
  const visible = rows.filter(
    (row) =>
      !search ||
      search(row).toLowerCase().includes(keyword.toLowerCase().trim()),
  );
  if (sort)
    visible.sort((left, right) => {
      const selector = columns[sort.index]?.sort;
      if (!selector) return 0;
      const a = selector(left),
        b = selector(right);
      return (
        (typeof a === "number" && typeof b === "number"
          ? a - b
          : String(a).localeCompare(String(b))) * (sort.ascending ? 1 : -1)
      );
    });
  return (
    <div className="table-panel">
      {(search || filter) && (
        <div className="table-toolbar">
          {search && (
            <label className="search-field">
              <Search size={16} aria-hidden />
              <input
                type="search"
                aria-label={`Search ${caption.toLowerCase()}`}
                placeholder="Search this page…"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </label>
          )}
          {filter}
        </div>
      )}
      {visible.length ? (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">{caption}</caption>
            <thead>
              <tr>
                {columns.map((c, index) => (
                  <th
                    key={c.title}
                    scope="col"
                    aria-sort={
                      sort?.index === index
                        ? sort.ascending
                          ? "ascending"
                          : "descending"
                        : undefined
                    }
                  >
                    {c.sort ? (
                      <button
                        className="sort-button"
                        onClick={() =>
                          setSort({
                            index,
                            ascending:
                              sort?.index === index ? !sort.ascending : true,
                          })
                        }
                      >
                        {c.title}
                        <ArrowDownUp size={12} aria-hidden />
                      </button>
                    ) : (
                      c.title
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visible.map((row) => (
                <tr key={row.id}>
                  {columns.map((c) => (
                    <td key={c.title}>{c.render(row)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty title={rows.length ? "No matches on this page" : empty} />
      )}
      {(next || previous) && (
        <div className="pager">
          <span>{visible.length} shown on this page</span>
          <div>
            <Button variant="outline" disabled={!previous} onClick={previous}>
              <ArrowLeft size={14} /> Previous
            </Button>
            <Button variant="outline" disabled={!cursor} onClick={next}>
              Next <ArrowRight size={14} />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

export function useCursor(path: string) {
  const [position, setPosition] = useState<(string | null)[]>([null]);
  const current = position.at(-1);
  const query = new URLSearchParams({ limit: "25" });
  if (current) query.set("after", current);
  return {
    url: `${path}?${query}`,
    next: (value: string) => setPosition((v) => [...v, value]),
    previous:
      position.length > 1
        ? () => setPosition((v) => v.slice(0, -1))
        : undefined,
  };
}
