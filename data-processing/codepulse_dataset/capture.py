from datetime import UTC, datetime
from uuid import uuid4
from xml.etree import ElementTree

from defusedxml.ElementTree import fromstring

from backend.analysis.git import Git
from backend.security.sandbox import committed_snapshot, pytest_in_container, validate_targets
from codepulse_dataset.io import hash_file, iso, repository, write_json


def git(repo, *args):
    return Git(repo).run(*args).decode("utf-8").strip()


def minimize_junit(data):
    root = fromstring(data, forbid_dtd=True)
    output = ElementTree.Element("testsuite")
    for case in root.iter("testcase"):
        attributes = {key: case.get(key, "")[:256] for key in ("classname", "name", "time")}
        clean = ElementTree.SubElement(output, "testcase", attributes)
        for child in case:
            if child.tag in ("failure", "error", "skipped"):
                ElementTree.SubElement(clean, child.tag)
    return ElementTree.tostring(output, encoding="utf-8")


def capture(repo, output, name, authorization, targets):
    if not authorization.strip():
        raise ValueError("An authorization reference is required")
    name = repository(name)
    validate_targets(targets)
    if any(not target.endswith(".py") for target in targets):
        raise ValueError("Specify explicit pytest file paths")
    commit, tree, archive = committed_snapshot(repo)
    collection = pytest_in_container(archive, "collect", targets)
    candidates = sorted(
        {
            line.strip()[:1024]
            for line in collection.output.decode("utf-8", "replace").splitlines()
            if "::" in line and line.split("::", 1)[0].endswith(".py")
        }
    )
    if not candidates:
        raise ValueError("No pre-run test candidates collected")
    collect_at = datetime.now(UTC)
    start = datetime.now(UTC)
    run = pytest_in_container(archive, "run", targets)
    finished = datetime.now(UTC)
    if (run.python, run.pytest) != (collection.python, collection.pytest):
        raise ValueError("Sandbox runtime changed between collection and execution")
    result = minimize_junit(run.output)
    output.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    artifact = output / f"{run_id}.xml"
    artifact.write_bytes(result)
    from hashlib import sha256

    options = {
        "kind": "controlled_pytest",
        "classification": "real",
        "authorization": authorization,
        "repository": name,
        "sha": commit,
        "git_tree": tree,
        "run_id": run_id,
        "started_at": iso(start),
        "observed_at": iso(finished),
        "candidates_at": iso(collect_at),
        "candidates": candidates,
        "exit_code": run.status,
        "junit_file": artifact.name,
        "sha256": hash_file(artifact),
        "raw_junit_sha256": sha256(run.output).hexdigest(),
        "pytest_targets": targets,
        "python": run.python,
        "pytest": f"pytest {run.pytest}",
        "dependency_lock_sha256": None,
    }
    write_json(output / f"{run_id}.json", options)
    return run_id
