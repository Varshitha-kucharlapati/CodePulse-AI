import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_database_integration import seed_repository

from backend import main
from backend.analysis.engine import compare
from backend.analysis.git import AnalysisError
from backend.analysis.metrics import python_metrics
from backend.database.models import CIBuild, Commit, SoftwareFailure
from backend.database.session import organization_session

BEFORE = """import os
from .helpers import answer as lookup

class Worker:
    def run(self, value):
        try:
            if value:
                return lookup(value)
        except ValueError:
            return 0
        return 1
"""
AFTER = "import json\n" + BEFORE.replace(
    "except ValueError:", "except (ValueError, TypeError):"
).replace("        return 1", "        return 2")


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def commit(repo):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.email=unit@example.com",
        "-c",
        "user.name=Unit",
        "commit",
        "-qm",
        "fixture",
    )
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def revisions(tmp_path):
    repo = tmp_path / "repository"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    write(repo / "worker.py", BEFORE)
    write(repo / "tests" / "test_worker.py", "def test_worker():\n    assert True\n")
    write(repo / "README.md", "version one\n")
    base = commit(repo)
    write(repo / "worker.py", AFTER)
    write(repo / "tests" / "test_worker.py", "def test_worker():\n    assert 2 == 2\n")
    write(repo / "broken.py", "def invalid(\n")
    write(repo / "README.md", "version two\n")
    (repo / "raw.py").write_bytes(b"\x00\xff\x00")
    write(repo / "large.py", "x = 1\n" * 40000)
    return repo, base, commit(repo)


def test_ast_and_radon_known_values_without_executing_source():
    result = python_metrics(BEFORE.encode())
    assert result["status"] == "analyzed"
    assert result["lines"] == {
        "physical": 11,
        "logical": 10,
        "source": 10,
        "blank": 1,
        "comments": 0,
    }
    assert result["cyclomatic_complexity"] == 4
    assert result["function_count"] == result["class_count"] == 1
    assert result["max_nesting_depth"] == 2
    assert result["functions"]["Worker.run#1"]["length_lines"] == 7
    assert result["functions"]["Worker.run#1"]["cyclomatic_complexity"] == 3
    assert result["maintainability_index"] == 100.0
    assert {item["kind"] for item in result["imports"]} == {"relative", "stdlib"}
    assert (
        python_metrics(b'raise RuntimeError("source must not execute")\n')["status"] == "analyzed"
    )
    assert (
        python_metrics("# coding: latin-1\nvalue = 'café'\n".encode("latin-1"))["status"]
        == "analyzed"
    )


def test_real_git_comparison_reports_churn_history_and_partial_metrics(revisions):
    repo, base, head = revisions
    result = compare(repo, base, head)
    assert result["status"] == "partial"
    assert result["summary"]["changed_files"] == 6
    assert result["summary"]["binary_files"] == 1
    assert result["summary"]["test_files_modified"] == 1
    rows = {file["path"]: file for file in result["files"]}
    worker = rows["worker.py"]
    assert (worker["added_lines"], worker["deleted_lines"], worker["churn"]) == (3, 2, 5)
    assert worker["history"] == {"prior_commits": 1, "capped": False}
    assert worker["dependency_changes"] == {"added": ["json"], "removed": []}
    assert [item["id"] for item in worker["changed_functions"]] == ["Worker.run#1"]
    assert worker["changed_exception_blocks"][0]["current"]["handlers"] == [
        "(ValueError, TypeError)"
    ]
    assert rows["broken.py"]["current"]["status"] == "invalid_syntax"
    assert rows["large.py"]["current"]["status"] == "file_size_limit"
    assert rows["raw.py"]["current"]["status"] == "binary"
    assert rows["README.md"]["current"]["status"] == "unsupported_file_type"


def test_renames_and_file_limit(tmp_path, monkeypatch):
    repo = tmp_path
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    write(repo / "a.py", BEFORE)
    base = commit(repo)
    (repo / "a.py").rename(repo / "b.py")
    head = commit(repo)
    result = compare(repo, base, head)
    file = result["files"][0]
    assert file["renamed"] and file["previous_path"] == "a.py"
    assert file["churn"] == 0 and file["changed_functions"] == []
    assert result["status"] == "complete"
    write(repo / "new.py", "def added():\n    pass\n")
    fresh = commit(repo)
    monkeypatch.setattr("backend.analysis.engine.FILE_LIMIT", 1)
    limited = compare(repo, base, fresh)
    assert limited["status"] == "partial"
    assert limited["summary"]["changed_files"] == 2
    assert limited["issues"] == ["file_count_limit"]
    with pytest.raises(AnalysisError, match="invalid_commit"):
        compare(repo, "--help", head)


@pytest.mark.postgres
def test_analysis_api_persists_results_and_rejects_other_tenants(monkeypatch, migrated, revisions):
    repo, base, head = revisions
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    origin = "http://localhost:5173"

    def register(client):
        uid = uuid4().hex
        receipt = client.post(
            "/api/auth/register",
            json={
                "email": f"{uid}@example.com",
                "display_name": "Analyzer",
                "password": "test-only-password-123",
            },
        ).json()
        token = {"Authorization": f"Bearer {receipt['access_token']}"}
        org = client.post(
            "/api/v1/organizations", headers=token, json={"name": "Test", "slug": uid}
        ).json()
        return UUID(org["id"]), UUID(receipt["user_id"]), token

    with TestClient(main.app, base_url=origin, headers={"Origin": origin}) as client:
        organization, actor, headers = register(client)
        outsider, _, other_headers = register(client)
        with organization_session(migrated, organization, actor) as session:
            record = seed_repository(session, uuid4().int % (2**62) + 1)
        monkeypatch.setattr("backend.analysis.service.repository_path", lambda *_: Path(repo))
        url = f"/api/v1/organizations/{organization}/repositories/{record.id}/analysis"
        request = {"base_sha": base, "head_sha": head}
        created = client.post(url, headers=headers, json=request)
        assert created.status_code == 200, created.text
        assert client.get(url, headers=headers, params=request).json() == created.json()
        assert client.post(url, headers=headers, json=request).json()["id"] == created.json()["id"]
        assert client.get(url, headers=other_headers, params=request).status_code == 403
        assert (
            client.get(
                url.replace(str(organization), str(outsider)), headers=other_headers, params=request
            ).status_code
            == 404
        )
        assert client.get(url, params=request).status_code == 401
        monkeypatch.setattr("backend.analysis.routes.repository_path", lambda *_: Path(repo))
        graph_url = url + "/dependency-graph"
        response = client.post(graph_url, headers=headers, json=request)
        assert response.status_code == 200, response.text
        assert "worker" in response.json()["head"]["changed"]
        assert client.post(graph_url, json=request).status_code == 401
        assert client.post(graph_url, headers=other_headers, json=request).status_code == 403
        outside_url = graph_url.replace(str(organization), str(outsider))
        assert client.post(outside_url, headers=other_headers, json=request).status_code == 404
        monkeypatch.setattr("backend.regression.routes.repository_path", lambda *_: Path(repo))
        budget_url = url.removesuffix("/analysis") + "/test-recommendations"
        mandatory = "tests/test_worker.py::test_worker"
        budget_request = {
            **request,
            "budget_ms": 50,
            "unknown_duration_ms": 20,
            "mandatory_test_ids": [mandatory],
        }
        response = client.post(budget_url, headers=headers, json=budget_request)
        assert response.status_code == 200, response.text
        plan = response.json()
        assert plan["method"] == "deterministic_dependency_heuristic"
        assert plan["selected"][0]["test_id"] == mandatory
        assert plan["selected"][0]["failure_probability"] is None
        assert plan["wider_testing_recommended"]
        assert client.post(budget_url, json=budget_request).status_code == 401
        assert (
            client.post(budget_url, headers=other_headers, json=budget_request).status_code == 403
        )
        outside_budget = budget_url.replace(str(organization), str(outsider))
        assert (
            client.post(outside_budget, headers=other_headers, json=budget_request).status_code
            == 404
        )

        from backend.release import service as release_service

        monkeypatch.setattr(release_service, "repository_path", lambda *_: Path(repo))
        past = datetime.now(UTC) - timedelta(days=4)
        with organization_session(migrated, organization, actor) as session:
            for sha, days in ((base, 0), (head, 1)):
                session.add(
                    Commit(
                        organization_id=organization,
                        repository_id=record.id,
                        sha=sha,
                        message="fixture",
                        authored_at=past + timedelta(days=days),
                        committed_at=past + timedelta(days=days),
                    )
                )
            session.flush()
            builds = []
            for index, sha in enumerate((base, head)):
                build = CIBuild(
                    organization_id=organization,
                    repository_id=record.id,
                    provider="github_actions",
                    external_run_id=str(index + 10),
                    commit_sha=sha,
                    status="completed",
                    conclusion="failure",
                    updated_at=past + timedelta(days=index + 1, hours=1),
                    github_run={
                        "head_sha": sha,
                        "run_started_at": past.isoformat(),
                        "updated_at": (past + timedelta(minutes=5)).isoformat(),
                    },
                )
                session.add(build)
                session.flush()
                session.add(
                    SoftwareFailure(
                        organization_id=organization,
                        repository_id=record.id,
                        build_id=build.id,
                        fingerprint="worker-error",
                        kind="traceback",
                        message="ValueError",
                        updated_at=build.updated_at,
                        occurred_at=build.updated_at,
                    )
                )
                builds.append(build)
        release_url = url.removesuffix("/analysis") + "/release-risk"
        release_request = {
            "current_sha": head,
            "previous_sha": base,
            "current_log_excerpts": [
                {
                    "build_id": str(builds[1].id),
                    "excerpt": 'File "worker.py", line 8, in run\nValueError: private',
                }
            ],
        }
        reply = client.post(release_url, headers=headers, json=release_request)
        assert reply.status_code == 200, reply.text
        assessment = reply.json()
        assert assessment["decision_mode"] == "advisory"
        assert assessment["threshold_validation"]["ordered_observed_failure_rates"] is False
        assert assessment["current"]["category"] == "high"
        assert assessment["current"]["prediction"]["history"]["build_count"] == 1
        assert assessment["previous"]["prediction"]["status"] == "insufficient_data"
        assert assessment["current"]["root_cause_hypotheses"][0]["subject"] == "worker"
        assert assessment["current"]["confirmed_diagnoses"] == []
        assert assessment["current"]["historical_similar_failures"][0]["shared_failure_fingerprint"]
        assert "ValueError: private" not in reply.text
        assert client.post(release_url, json=release_request).status_code == 401
        assert (
            client.post(release_url, headers=other_headers, json=release_request).status_code == 403
        )
        release_request["current_log_excerpts"][0]["build_id"] = str(builds[0].id)
        assert client.post(release_url, headers=headers, json=release_request).status_code == 422
