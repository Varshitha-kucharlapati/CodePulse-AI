"""Static Python dependency evidence over immutable Git snapshots."""

import ast
from collections import defaultdict
from pathlib import PurePosixPath

import networkx as nx

from backend.analysis.git import AnalysisError, Git


def module_name(path):
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts[:1] == ["src"]:
        parts.pop(0)
    if parts[-1:] == ["__init__"]:
        parts.pop()
    return ".".join(parts)


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        if prefix:
            return prefix + "." + node.attr
    return ""


class Index(ast.NodeVisitor):
    def __init__(self, module, path, graph, module_names):
        self.module = self.scope = module
        self.package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
        self.module_names = module_names
        self.collisions = set()
        self.graph = graph
        self.bindings = defaultdict(lambda: defaultdict(set))
        self.parents = {}
        self.references = []

    def bind(self, name, target):
        self.bindings[self.scope][name].add(target)

    def definition(self, node):
        parent = self.scope
        child = parent + "." + node.name
        if child in self.module_names:
            self.collisions.add(child)
            self.bind(node.name, None)
            return
        kind = "class" if isinstance(node, ast.ClassDef) else "function"
        self.graph.add_node(child, module=self.module, kind=kind)
        self.bind(node.name, child)
        for expr in node.decorator_list:
            self.visit(expr)
        if kind == "class":
            for base in node.bases:
                self.references.append((parent, child, base, "inherits"))
        else:
            for expr in node.args.defaults + node.args.kw_defaults:
                if expr:
                    self.visit(expr)
        self.parents[child] = parent
        self.scope = child
        if kind == "function":
            for arg in ast.walk(node.args):
                if isinstance(arg, ast.arg):
                    self.bind(arg.arg, None)
        for stmt in node.body:
            self.visit(stmt)
        self.scope = parent

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = definition

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store | ast.Del):
            self.bind(node.id, None)

    def visit_Import(self, node):
        for alias in node.names:
            root = alias.name.split(".")[0]
            self.bind(alias.asname or root, alias.name if alias.asname else root)
            self.references.append((self.scope, self.scope, (alias.name, ""), "imports"))

    def visit_ImportFrom(self, node):
        parts = self.package.split(".") if self.package else []
        if node.level > len(parts):
            prefix = "<invalid relative import>"
        else:
            prefix = ".".join(parts[: len(parts) + 1 - node.level]) if node.level else ""
        prefix = ".".join(filter(None, [prefix, node.module]))
        for alias in node.names:
            target = ".".join(filter(None, [prefix, alias.name]))
            self.bind(alias.asname or alias.name, target)
            self.references.append((self.scope, self.scope, (target, prefix), "imports"))

    def visit_Call(self, node):
        self.references.append((self.scope, self.scope, node.func, "calls"))
        self.generic_visit(node)

    def resolve(self, scope, expr):
        name = dotted(expr)
        root, _, tail = name.partition(".")
        while scope:
            values = self.bindings[scope].get(root)
            if values:
                if len(values) == 1 and None not in values:
                    return ".".join(filter(None, [next(iter(values)), tail])), "confirmed"
                parent = self.parents.get(scope)
                if (
                    root in {"self", "cls"}
                    and parent
                    and self.graph.nodes[parent]["kind"] == "class"
                ):
                    return parent + "." + tail, "inferred"
                break
            scope = self.parents.get(scope)
            while scope and self.graph.nodes[scope]["kind"] == "class":
                scope = self.parents.get(scope)
        return None, "unresolved"


def snapshot(git, sha):
    graph = nx.MultiDiGraph()
    indexes = []
    gaps = []
    paths = defaultdict(list)
    for entry in git.run("ls-tree", "-rz", sha).split(b"\0"):
        if not entry:
            continue
        header, raw = entry.split(b"\t", 1)
        if not raw.endswith(b".py"):
            continue
        path = raw.decode("utf-8", "replace")
        mode, _, oid = header.split()
        paths[module_name(path)].append((path, mode, oid))
    if sum(map(len, paths.values())) > 2000:
        raise AnalysisError("graph_module_limit")
    for module, candidates in sorted(paths.items()):
        if len(candidates) != 1 or not module:
            gaps.extend({"path": p, "reason": "ambiguous_module"} for p, _, _ in candidates)
            continue
        path, mode, oid = candidates[0]
        file = PurePosixPath(path)
        graph.add_node(
            module,
            module=module,
            kind="module",
            path=path,
            test=(
                "tests" in file.parts
                or file.name.startswith("test_")
                or file.name.endswith("_test.py")
            ),
        )
        try:
            if mode not in (b"100644", b"100755"):
                raise AnalysisError("unsupported_git_object")
            tree = ast.parse(git.blob(oid.decode("ascii")))
            index = Index(module, path, graph, paths)
            index.visit(tree)
            indexes.append(index)
            gaps.extend(
                {"path": path, "symbol": name, "reason": "ambiguous_symbol"}
                for name in sorted(index.collisions)
            )
        except (SyntaxError, ValueError, RecursionError):
            gaps.append({"path": path, "reason": "invalid_or_deep_syntax"})
        except AnalysisError as error:
            if str(error) not in {"file_size_limit", "unsupported_git_object"}:
                raise
            gaps.append({"path": path, "reason": str(error)})
    unresolved = []
    modules = nx.DiGraph()
    modules.add_nodes_from(n for n, data in graph.nodes(data=True) if data["kind"] == "module")
    ambiguous = {name for index in indexes for name in index.collisions}
    for index in indexes:
        for scope, source, expr, relation in index.references:
            if relation == "imports":
                target, fallback = expr
                display = target
                if target not in graph:
                    target = fallback if fallback != index.module else None
                confidence = "confirmed"
            else:
                target, confidence = index.resolve(scope, expr)
                display = dotted(expr) or type(expr).__name__
            if (
                target in ambiguous
                or target not in graph
                or (relation == "calls" and graph.nodes[target]["kind"] == "module")
                or (relation == "inherits" and graph.nodes[target]["kind"] != "class")
            ):
                unresolved.append(
                    dict(
                        source=source,
                        expression=display,
                        relation=relation,
                        confidence="unresolved",
                    )
                )
                continue
            graph.add_edge(
                source, target, key=relation + confidence, relation=relation, confidence=confidence
            )
            a, b = index.module, graph.nodes[target]["module"]
            if confidence == "confirmed" and (a != b or relation == "imports" and target == a):
                modules.add_edge(a, b)
    return graph, modules, unresolved, gaps


def summarize(modules, seeds):
    reverse = modules.reverse(copy=False)
    distances = nx.multi_source_dijkstra_path_length(reverse, seeds, weight=None) if seeds else {}
    rows = []
    for module, distance in sorted(distances.items(), key=lambda item: (item[1], item[0])):
        criticality = len(set(reverse.successors(module)) - {module}) / max(1, len(modules) - 1)
        rows.append(
            dict(
                module=module,
                distance=distance,
                criticality=criticality,
                impact_score=(1 + criticality) / (2 * (1 + distance)),
            )
        )
    cycles = sorted(
        sorted(c)
        for c in nx.strongly_connected_components(modules)
        if len(c) > 1 or modules.has_edge(next(iter(c)), next(iter(c)))
    )
    return rows, cycles


def analyze(path, base, head):
    git = Git(path)
    changed = list(git.changes(git.commit(base), git.commit(head)))
    result = {"base_sha": base, "head_sha": head}
    for key, sha, side in [("base", base, 0), ("head", head, 1)]:
        graph, modules, unresolved, gaps = snapshot(git, sha)
        paths = {change[side] for change in changed}
        seeds = {m for m in modules if graph.nodes[m]["path"] in paths}
        affected, cycles = summarize(modules, seeds)
        tests = [row for row in affected if graph.nodes[row["module"]]["test"]]
        test_map = {row["module"]: [] for row in affected}
        for test in tests:
            name = test["module"]
            for dependency in nx.single_source_shortest_path_length(modules, name):
                if dependency in test_map:
                    test_map[dependency].append(name)
        result[key] = dict(
            nodes=[dict(id=n, **attrs) for n, attrs in graph.nodes(data=True)],
            edges=[dict(source=s, target=t, **attrs) for s, t, attrs in graph.edges(data=True)],
            unresolved=unresolved,
            gaps=gaps,
            changed=sorted(seeds),
            affected=affected,
            associated_tests=tests,
            tests_by_module=test_map,
            circular_groups=cycles,
        )
    return result
