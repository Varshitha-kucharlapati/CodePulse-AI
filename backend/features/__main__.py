import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.features import build_features, fit_preprocessor, transform


def read_rows(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def write_json(path, items, *, lines=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        with staged.open("w", encoding="utf-8", newline="\n") as stream:
            for item in items:
                stream.write(
                    json.dumps(item, sort_keys=True, allow_nan=False, indent=None if lines else 2)
                )
                stream.write("\n")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def read_splits(path):
    result = {}
    for item in read_rows(path):
        if item["id"] in result:
            raise ValueError("Duplicate split row")
        result[item["id"]] = item["fold"]
    return result


def constructed(path, level):
    for record in read_rows(path):
        result = build_features(record)
        if level == "commit":
            yield result["commit"]
        else:
            yield from result["files"]


def main():
    parser = argparse.ArgumentParser(description="Build and freeze CodePulse feature preprocessing")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    fit = commands.add_parser("fit")
    apply = commands.add_parser("transform")
    for command in (build, fit, apply):
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
    for command in (build, fit):
        command.add_argument("--level", choices=("commit", "file"), default="commit")
    fit.add_argument("--splits", type=Path, required=True)
    fit.add_argument("--no-scale", action="store_true")
    apply.add_argument("--artifact", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        write_json(args.output, constructed(args.input, args.level))
    elif args.command == "fit":
        fitted = fit_preprocessor(
            read_rows(args.input),
            read_splits(args.splits),
            level=args.level,
            scale=not args.no_scale,
        )
        write_json(args.output, [fitted], lines=False)
    else:
        artifact = json.loads(args.artifact.read_text(encoding="utf-8"))
        write_json(args.output, (transform(row, artifact) for row in read_rows(args.input)))


if __name__ == "__main__":
    main()
