import ast
import io
import sys
import tokenize
from collections import Counter

from radon.metrics import mi_visit
from radon.raw import analyze
from radon.visitors import ComplexityVisitor

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITIONS = (*FUNCTIONS, ast.ClassDef)
HANDLERS = (ast.Try, ast.TryStar)
CONTROL = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.TryStar,
    ast.ExceptHandler,
    ast.Match,
)


def node_span(node):
    decorators = getattr(node, "decorator_list", ())
    return min((item.lineno for item in decorators), default=node.lineno), node.end_lineno


class Structure(ast.NodeVisitor):
    def __init__(self):
        self.functions = {}
        self.handlers = {}
        self.imports = set()
        self.classes = 0
        self.scope = []
        self.ordinal = Counter()
        self.depth = 0
        self.maximum_depth = 0

    def visit(self, node):
        if isinstance(node, DEFINITIONS):
            name = ".".join([*self.scope, node.name])
            self.ordinal[name] += 1
            key = f"{name}#{self.ordinal[name]}"
            start, end = node_span(node)
            if isinstance(node, ast.ClassDef):
                self.classes += 1
            else:
                self.functions[key] = {
                    "name": name,
                    "start_line": start,
                    "end_line": end,
                    "length_lines": end - start + 1,
                    "cyclomatic_complexity": ComplexityVisitor.from_ast(node)
                    .functions[0]
                    .complexity,
                }
            self.scope.append(node.name)
            previous, self.depth = self.depth, 0
            self.generic_visit(node)
            self.depth = previous
            self.scope.pop()
            return
        if isinstance(node, HANDLERS):
            label = ".".join(self.scope) or "<module>"
            self.ordinal[(label, "try")] += 1
            start, end = node_span(node)
            self.handlers[f"{label}:try#{self.ordinal[(label, 'try')]}"] = {
                "scope": label,
                "start_line": start,
                "end_line": end,
                "handlers": [
                    ast.unparse(item.type)[:256] if item.type else None for item in node.handlers
                ],
                "finally": bool(node.finalbody),
                "kind": type(node).__name__,
            }
        if isinstance(node, CONTROL):
            self.depth += 1
            self.maximum_depth = max(self.maximum_depth, self.depth)
            self.generic_visit(node)
            self.depth -= 1
            return
        super().visit(node)

    def visit_Import(self, node):
        for entry in node.names:
            self.imports.add((entry.name, None, entry.asname))

    def visit_ImportFrom(self, node):
        for entry in node.names:
            self.imports.add(("." * node.level + (node.module or ""), entry.name, entry.asname))


def python_metrics(blob):
    if b"\x00" in blob:
        return {"status": "binary"}
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(blob).readline)
        source = blob.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
        tree = ast.parse(source)
    except SyntaxError as exc:
        return {"status": "invalid_syntax", "line": exc.lineno}
    except (UnicodeError, LookupError):
        return {"status": "invalid_encoding"}
    except RecursionError:
        return {"status": "structure_limit"}
    try:
        if sum(1 for _ in ast.walk(tree)) > 16000:
            return {"status": "structure_limit"}
        structure = Structure()
        structure.visit(tree)
        raw = analyze(source)
        imports = [
            {
                "module": module,
                "member": member,
                "alias": alias,
                "dependency": module.split(".")[0] if not module.startswith(".") else module,
                "kind": "relative"
                if module.startswith(".")
                else "stdlib"
                if module.split(".")[0] in sys.stdlib_module_names
                else "absolute",
            }
            for module, member, alias in sorted(
                structure.imports, key=lambda item: tuple(v or "" for v in item)
            )
        ]
        return {
            "status": "analyzed",
            "lines": {
                "physical": raw.loc,
                "logical": raw.lloc,
                "source": raw.sloc,
                "blank": raw.blank,
                "comments": raw.comments,
            },
            "cyclomatic_complexity": ComplexityVisitor.from_ast(tree).total_complexity,
            "maintainability_index": round(mi_visit(source, multi=False), 4),
            "function_count": len(structure.functions),
            "class_count": structure.classes,
            "max_nesting_depth": structure.maximum_depth,
            "functions": structure.functions,
            "exception_blocks": structure.handlers,
            "imports": imports,
        }
    except (RecursionError, ValueError, SyntaxError, tokenize.TokenError, IndexError):
        return {"status": "metric_limit"}
