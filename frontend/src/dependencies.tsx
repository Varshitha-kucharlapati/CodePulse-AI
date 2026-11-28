import { useState, type FormEvent } from "react";
import { api } from "./auth";

type Snapshot = {
  nodes: { id: string; kind: string }[];
  edges: {
    source: string;
    target: string;
    relation: string;
    confidence: string;
  }[];
  changed: string[];
  tests_by_module: Record<string, string[]>;
  affected: { module: string; distance: number; impact_score: number }[];
  associated_tests: { module: string }[];
  circular_groups: string[][];
  unresolved: { source: string; expression: string; relation: string }[];
  gaps: { path: string; reason: string }[];
};

export function DependencyGraph({
  path,
  standalone = false,
  base = "",
  head = "",
}: {
  path: string;
  standalone?: boolean;
  base?: string;
  head?: string;
}) {
  const [data, setData] = useState<Record<"base" | "head", Snapshot>>();
  const [side, setSide] = useState<"base" | "head">("head");
  const [focus, setFocus] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    setData(undefined);
    try {
      const result = await api<Record<"base" | "head", Snapshot>>(
        path + "/analysis/dependency-graph",
        "POST",
        Object.fromEntries(form),
      );
      setData(result);
      setSide("head");
      setFocus("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Graph unavailable");
    } finally {
      setBusy(false);
    }
  }
  const graph = data?.[side];
  const selected = focus || graph?.changed[0] || graph?.nodes[0]?.id;
  const edges =
    graph?.edges.filter(
      (e) => e.source === selected || e.target === selected,
    ) ?? [];
  return (
    <details open={standalone || undefined}>
      <summary>Change impact</summary>
      <form onSubmit={load}>
        {["base", "head"].map((key) => (
          <label key={key}>
            {key === "base" ? "Previous commit SHA" : "Current commit SHA"}
            <input
              name={key + "_sha"}
              defaultValue={key === "base" ? base : head}
              required
              pattern="([a-f0-9]{40}|[a-f0-9]{64})"
            />
          </label>
        ))}
        <button disabled={busy}>
          {busy ? "Analyzing…" : "Analyze dependencies"}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {graph && (
        <section>
          <label>
            Revision
            <select
              value={side}
              onChange={(e) => {
                setSide(e.target.value as "base" | "head");
                setFocus("");
              }}
            >
              <option value="head">Current</option>
              <option value="base">Previous</option>
            </select>
          </label>
          <label>
            Explore node
            <select
              value={selected ?? ""}
              onChange={(e) => setFocus(e.target.value)}
            >
              {graph.nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.id} ({n.kind})
                </option>
              ))}
            </select>
          </label>
          {edges.length > 0 && (
            <svg
              viewBox="0 0 600 230"
              role="img"
              aria-label="Selected node and its first eight dependency relationships"
            >
              <title>Neighborhood of {selected}</title>
              {edges.slice(0, 8).map((e, i) => {
                const incoming = e.target === selected;
                const neighbor = incoming ? e.source : e.target;
                const y = 20 + i * 27;
                return (
                  <g
                    key={JSON.stringify(e)}
                    onClick={() => setFocus(neighbor)}
                    style={{ cursor: "pointer" }}
                  >
                    <title>
                      {e.source} → {e.target} ({e.relation}, {e.confidence})
                    </title>
                    <line
                      x1="110"
                      y1="112"
                      x2="300"
                      y2={y}
                      stroke="currentColor"
                      strokeDasharray={
                        e.confidence === "inferred" ? "4 4" : undefined
                      }
                    />
                    <text x="306" y={y + 4} fill="currentColor" fontSize="12">
                      {incoming ? "←" : "→"} {neighbor}
                    </text>
                  </g>
                );
              })}
              <circle cx="110" cy="112" r="6" fill="currentColor" />
              <text x="2" y="135" fontSize="12" fill="currentColor">
                {selected}
              </text>
            </svg>
          )}
          <ul aria-label="Dependency neighborhood">
            {edges.map((e) => (
              <li key={JSON.stringify(e)}>
                <button onClick={() => setFocus(e.source)}>{e.source}</button> →{" "}
                {e.relation} ({e.confidence}) →{" "}
                <button onClick={() => setFocus(e.target)}>{e.target}</button>
              </li>
            ))}
          </ul>
          <details>
            <summary>Unresolved references for this node</summary>
            {graph.unresolved
              .filter((r) => r.source === selected)
              .map((r, i) => (
                <p key={i}>
                  {r.relation} · {r.expression}
                </p>
              ))}
          </details>
          <table>
            <caption>Affected modules</caption>
            <thead>
              <tr>
                <th>Module</th>
                <th>Distance</th>
                <th>Impact estimate</th>
                <th>Associated tests</th>
              </tr>
            </thead>
            <tbody>
              {graph.affected.map((a) => (
                <tr key={a.module}>
                  <td>{a.module}</td>
                  <td>{a.distance}</td>
                  <td>{a.impact_score.toFixed(3)}</td>
                  <td>{graph.tests_by_module[a.module]?.join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            Associated tests:{" "}
            {graph.associated_tests.map((t) => t.module).join(", ") ||
              "None identified"}
          </p>
          <p>
            Circular dependency groups:{" "}
            {graph.circular_groups.map((g) => g.join(", ")).join(" / ") ||
              "None identified"}
          </p>
          {graph.gaps.map((g) => (
            <p key={g.path}>
              {g.path} · {g.reason}
            </p>
          ))}
        </section>
      )}
    </details>
  );
}
