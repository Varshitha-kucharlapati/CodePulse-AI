import io
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import main
from backend.database.models import (
    Branch,
    CIBuild,
    CodeChange,
    Commit,
    PullRequest,
    Repository,
    SourceFile,
)
from backend.github.artifacts import junit_tests
from backend.github.client import GitHubClient, GitHubError, make_http
from backend.github.collect import parse_date

ORIGIN = "https://codepulse.example"


def test_pagination_etag_retry_and_rate_limit():
    calls = []
    sleeps = []

    def endpoint(request):
        calls.append(request)
        if request.url.path == "/limited":
            return httpx.Response(403, headers={"Retry-After": "75"})
        if request.url.path == "/retry" and sum(r.url.path == "/retry" for r in calls) == 1:
            return httpx.Response(503)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[{"id": 2}])
        if request.headers.get("If-None-Match") == '"fixture"':
            return httpx.Response(304)
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={
                "ETag": '"fixture"',
                "Link": '<https://api.github.com/items?page=2>; rel="next"',
            },
        )

    with httpx.Client(transport=httpx.MockTransport(endpoint)) as http:
        ns = (uuid4(),)
        client = GitHubClient(http, ns, token="example", sleep=sleeps.append)
        assert list(client.pages("/items")) == [{"id": 1}, {"id": 2}]
        assert list(client.pages("/items")) == [{"id": 1}, {"id": 2}]
        assert client.cache_hits == 1
        client.get("/retry")
        assert sleeps == [1]
        with pytest.raises(GitHubError) as caught:
            client.get("/limited")
        assert caught.value.retry_after == 75
        with pytest.raises(GitHubError, match="rate_limited"):
            client.get("/items")
        with pytest.raises(GitHubError, match="unsafe_api_redirect"):
            client.get("https://external.example/items")


def junit_archive(xml):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("reports/junit.xml", xml)
    return stream.getvalue()


def test_artifact_redirect_never_forwards_github_token():
    data = junit_archive(
        '<testsuite><testcase classname="Pkg" name="test" time="0.12">'
        "<failure/></testcase></testsuite>"
    )

    def endpoint(request):
        if request.url.host == "api.github.com":
            assert request.headers["Authorization"] == "Bearer server-token"
            return httpx.Response(
                302,
                headers={
                    "Location": "https://example.blob.core.windows.net/reports/test.zip?signature=secret"
                },
            )
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=data)

    with httpx.Client(
        transport=httpx.MockTransport(endpoint),
        headers={"Authorization": "Bearer fixture-default", "Cookie": "fixture=value"},
    ) as http:
        client = GitHubClient(http, ("artifact",), token="server-token")
        assert junit_tests(client.artifact("/archive")) == [("Pkg", "test", "failed", 120)]
    malicious = junit_archive('<!DOCTYPE a [<!ENTITY b "blocked">]><testsuite>&b;</testsuite>')
    with pytest.raises(GitHubError, match="invalid_test_artifact"):
        junit_tests(malicious)


def setup_org(client, slug):
    login = client.post(
        "/api/auth/register",
        json={
            "email": f"{slug}@example.com",
            "password": "test-only-password-0000",
            "display_name": "Verifier",
        },
    )
    assert login.status_code == 201, login.text
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    org = client.post(
        "/api/organizations", headers=bearer, json={"slug": slug, "name": "GitHub test"}
    )
    assert org.status_code == 201, org.text
    return org.json()["id"], bearer


@pytest.mark.postgres
def test_live_public_metadata_connects(monkeypatch, migrated):
    if os.getenv("CODEPULSE_TEST_GITHUB_LIVE") != "1":
        pytest.skip("Set CODEPULSE_TEST_GITHUB_LIVE=1 to compare with the GitHub REST API")
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    with make_http() as http:
        provider = GitHubClient(http, ("public-metadata-qa",), budget=2)
        try:
            remote = provider.get("/repos/actions/hello-world-javascript-action")
        except GitHubError as error:
            if error.code == "rate_limited":
                pytest.skip("GitHub rate limited the anonymous metadata lookup")
            raise
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "live-metadata-" + uuid4().hex)
        result = api.post(
            f"/api/v1/organizations/{org}/github/repositories",
            headers=actor,
            json={"owner": remote["owner"]["login"], "name": remote["name"]},
        )
        if result.status_code == 429 and result.json()["error"]["code"] == "rate_limited":
            pytest.skip("GitHub rate limited the anonymous repository connection")
        assert result.status_code == 201, result.text
        assert result.json()["github"]["id"] == remote["id"]
        assert result.json()["default_branch"] == remote["default_branch"]


@pytest.mark.postgres
def test_live_public_repository_matches_rest_api(monkeypatch, migrated):
    if os.getenv("CODEPULSE_TEST_GITHUB_LIVE") != "1":
        pytest.skip("Set CODEPULSE_TEST_GITHUB_LIVE=1 to compare with the GitHub REST API")
    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    repo_path = "/repos/actions/hello-world-javascript-action"
    with make_http() as http:
        budget = http.get("https://api.github.com/rate_limit")
        budget.raise_for_status()
        available = budget.json()["resources"]["core"]["remaining"]
        if available < 58:
            pytest.skip(f"Full GitHub comparison needs 58 anonymous requests, {available} remain")
        provider = GitHubClient(http, ("independent-rest-comparison",), budget=10)
        remote = provider.get(repo_path)
        branches = list(provider.pages(repo_path + "/branches"))
        head = next(
            branch["commit"]["sha"]
            for branch in branches
            if branch["name"] == remote["default_branch"]
        )
        commit = provider.get(repo_path + "/commits/" + head)
        pull = provider.get(repo_path + "/pulls/279")
        run = provider.get(repo_path + "/actions/runs/45646149462")

    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        org, actor = setup_org(api, "live-" + uuid4().hex)
        other, outsider = setup_org(api, "outside-" + uuid4().hex)
        root = f"/api/organizations/{org}/github/repositories"
        assert (
            api.post(
                root, headers=outsider, json={"owner": "actions", "name": remote["name"]}
            ).status_code
            == 403
        )
        response = api.post(root, headers=actor, json={"owner": "actions", "name": remote["name"]})
        assert response.status_code == 201, response.text
        repo = response.json()
        assert repo["github"]["id"] == remote["id"]
        assert repo["default_branch"] == remote["default_branch"]
        assert repo["github"]["created_at"] == remote["created_at"]
        path = f"{root}/{repo['id']}"
        assert api.get(path).status_code == 401
        assert api.get(path, headers=outsider).status_code == 403
        assert (
            api.get(
                f"/api/organizations/{other}/github/repositories/{repo['id']}", headers=outsider
            ).status_code
            == 404
        )

        window = {"since": "2026-11-25T00:00:00Z", "until": "2026-11-26T00:00:00Z", "budget": 52}
        sync = api.post(path + "/sync", headers=actor, json=window)
        assert sync.status_code == 200, sync.text
        report = sync.json()
        print("Live GitHub sync:", report)
        assert api.get(path, headers=actor).json()["sync"] == report

    with Session(migrated) as session:
        local_repo = session.get(Repository, UUID(repo["id"]))
        assert local_repo is not None
        assert local_repo.organization_id == UUID(org)
        assert local_repo.github_repository_id == remote["id"]
        local_branch = session.scalar(
            select(Branch).where(
                Branch.repository_id == local_repo.id,
                Branch.name == remote["default_branch"],
            )
        )
        assert local_branch is not None
        assert local_branch.head_commit_sha == head
        stored_commit = session.scalar(
            select(Commit).where(Commit.repository_id == local_repo.id, Commit.sha == head)
        )
        assert stored_commit.authored_at == parse_date(commit["commit"]["author"]["date"])
        assert stored_commit.committed_at == parse_date(commit["commit"]["committer"]["date"])
        updated_file = next(file for file in commit["files"] if file.get("patch"))
        change = session.scalar(
            select(CodeChange)
            .join(SourceFile, SourceFile.id == CodeChange.source_file_id)
            .where(
                CodeChange.repository_id == local_repo.id,
                CodeChange.commit_sha == head,
                SourceFile.path == updated_file["filename"],
            )
        )
        assert change.patch == updated_file["patch"]
        assert (change.additions, change.deletions) == (
            updated_file["additions"],
            updated_file["deletions"],
        )
        stored_pull = session.scalar(
            select(PullRequest).where(
                PullRequest.repository_id == local_repo.id,
                PullRequest.number == pull["number"],
            )
        )
        assert stored_pull.title == pull["title"]
        assert stored_pull.github_files["head_sha"] == pull["head"]["sha"]
        assert len(stored_pull.github_files["files"]) == pull["changed_files"]
        build = session.scalar(
            select(CIBuild).where(
                CIBuild.repository_id == local_repo.id,
                CIBuild.external_run_id == str(run["id"]),
                CIBuild.attempt == run["run_attempt"],
            )
        )
        assert (build.status, build.conclusion) == (run["status"], run["conclusion"])
        assert build.github_run["created_at"] == run["created_at"]
        assert build.github_run["head_sha"] == run["head_sha"]
        print("Verified public GitHub IDs:", remote["id"], head, pull["number"], run["id"])


@pytest.mark.postgres
def test_fixture_sync_deduplicates_captures_junit_and_advances_cursors(
    monkeypatch, migrated, tmp_path
):
    from test_source_analysis import commit as git_commit
    from test_source_analysis import git, write

    from backend.database.models import TestExecution
    from backend.github import service
    from backend.jobs.worker import work_once

    monkeypatch.setattr(main, "make_engine", lambda: migrated)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", ORIGIN)
    timestamp = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    stamp = timestamp.isoformat().replace("+00:00", "Z")
    git(tmp_path, "init", "-q")
    write(tmp_path / "worker.py", "def value(): return 1\n")
    write(tmp_path / "tests/test_worker.py", "from worker import value\ndef check(): value()\n")
    base = git_commit(tmp_path)
    write(tmp_path / "worker.py", "def value(): return 2\n")
    sha = git_commit(tmp_path)
    missing_sha = "b" * 40
    remote_id = 80901
    item = {
        "id": remote_id,
        "name": "fixture",
        "owner": {"login": "example"},
        "private": False,
        "default_branch": "main",
        "full_name": "example/fixture",
        "created_at": stamp,
    }
    changed = {
        "filename": "src/main.py",
        "status": "modified",
        "additions": 1,
        "deletions": 1,
        "patch": "@@ -1 +1 @@\n-old\n+new ✅",
    }
    commit = {
        "sha": sha,
        "commit": {
            "message": "change ✅",
            "author": {"date": stamp, "name": "Author"},
            "committer": {"date": stamp},
        },
        "files": [changed],
    }
    pr = {
        "number": 5,
        "title": "Test pull ✅",
        "state": "closed",
        "created_at": stamp,
        "closed_at": stamp,
        "merged_at": stamp,
        "updated_at": stamp,
        "base": {"sha": sha, "ref": "main"},
        "head": {"sha": sha, "ref": "test"},
    }
    run = {
        "id": 27,
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "failure",
        "head_sha": missing_sha,
        "created_at": stamp,
        "updated_at": stamp,
        "run_started_at": stamp,
    }
    archive = junit_archive(
        '<testsuite><testcase classname="tests.test_worker" name="check" time=".025">'
        "<failure/></testcase></testsuite>"
    )
    calls = []

    def endpoint(request):
        calls.append(request.url.path)
        if request.url.host == "example.blob.core.windows.net":
            return httpx.Response(200, content=archive)
        path = request.url.path.removeprefix(f"/repositories/{remote_id}")
        if request.url.path == "/repos/example/fixture" or not path:
            output = item
        elif path == "/branches":
            output = [{"name": "main", "commit": {"sha": sha}}]
        elif path == "/commits":
            output = [commit]
        elif path == f"/commits/{sha}":
            output = commit
        elif path == f"/commits/{missing_sha}":
            return httpx.Response(404)
        elif path == "/pulls":
            output = [pr]
        elif path == "/pulls/5/files":
            output = [changed]
        elif path == "/actions/runs":
            output = {"total_count": 1, "workflow_runs": [run]}
        elif path == "/actions/runs/27/artifacts":
            output = {"artifacts": [{"id": 226, "expired": False, "created_at": stamp}]}
        elif path == "/actions/artifacts/226/zip":
            return httpx.Response(
                302, headers={"Location": "https://example.blob.core.windows.net/test.zip"}
            )
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=output)

    monkeypatch.setattr(
        service, "make_http", lambda: httpx.Client(transport=httpx.MockTransport(endpoint))
    )
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as api:
        slug = "fixture-" + uuid4().hex
        org, actor = setup_org(api, slug)
        assert api.post("/api/v1/auth/logout").status_code == 204
        login = api.post(
            "/api/v1/auth/login",
            json={
                "email": f"{slug}@example.com",
                "password": "test-only-password-0000",
            },
        )
        assert login.status_code == 200, login.text
        actor = {"Authorization": "Bearer " + login.json()["access_token"]}
        root = f"/api/v1/organizations/{org}/github/repositories"
        attached = api.post(root, headers=actor, json={"owner": "example", "name": "fixture"})
        assert attached.status_code == 201, attached.text
        attached_again = api.post(root, headers=actor, json={"owner": "example", "name": "fixture"})
        assert attached_again.json()["id"] == attached.json()["id"]
        path = root + "/" + attached.json()["id"] + "/sync"
        first = api.post(path, headers=actor, json={})
        assert first.status_code == 202, first.text
        duplicate = api.post(path, headers=actor, json={})
        assert duplicate.json()["id"] == first.json()["id"]
        assert work_once(migrated)
        completed = api.get(first.headers["Location"], headers=actor)
        assert completed.json()["status"] == "succeeded", completed.text
        report = completed.json()["result"]
        repo_root = f"/api/v1/organizations/{org}/repositories/{attached.json()['id']}"
        commit_list = api.get(repo_root + "/commits?limit=1", headers=actor)
        assert commit_list.json()["items"][0]["sha"] == sha
        assert commit_list.json()["items"][0]["message"] == commit["commit"]["message"]
        assert api.get(repo_root + "/commits/" + sha, headers=actor).json()["sha"] == sha
        imported_pulls = api.get(repo_root + "/pull-requests", headers=actor)
        assert imported_pulls.json()["items"][0]["number"] == 5
        assert imported_pulls.json()["items"][0]["title"] == pr["title"]
        pull_detail = api.get(repo_root + "/pull-requests/5", headers=actor)
        assert pull_detail.json()["github_files"]["files"][0]["patch"] == changed["patch"]
        assert api.get(repo_root + "/pull-requests/6", headers=actor).status_code == 404
        assert api.get(repo_root + "/pull-requests", headers={}).status_code == 401
        build_list = api.get(repo_root + "/builds", headers=actor)
        build_id = build_list.json()["items"][0]["id"]
        tests = api.get(f"{repo_root}/builds/{build_id}/tests", headers=actor)
        assert tests.json()["items"][0]["outcome"] == "failed"
        notify_url = f"/api/v1/organizations/{org}/notifications"
        notification = api.get(notify_url, headers=actor).json()["items"][0]
        assert notification["payload"]["job_id"] == first.json()["id"]
        read = api.put(f"{notify_url}/{notification['id']}/read", headers=actor)
        assert read.json()["read_at"]
        assert report["counts"]["test_executions"] == 1
        assert report["counts"]["pull_files"] == 1
        assert report["issues"]["workflows:unavailable"] == 1
        repo_id = attached.json()["id"]
        monkeypatch.setenv(
            "CODEPULSE_ANALYSIS_REPOSITORIES",
            json.dumps(
                {
                    f"{org}/{repo_id}": str(tmp_path),
                }
            ),
        )
        comparison = {"base_sha": base, "head_sha": sha}
        source = api.post(repo_root + "/analysis", headers=actor, json=comparison)
        assert source.status_code == 200, source.text
        assert source.json()["files"][0]["path"] == "worker.py"
        prediction = api.post(
            repo_root + "/predictions/ci-failure",
            headers=actor,
            json={
                "commit_sha": sha,
            },
        )
        assert prediction.status_code == 200, prediction.text
        result = prediction.json()
        assert result["explanation"]["method"] == "tree_shap"
        assert result["explanation"]["history"]["failure_count"] == 1
        saved = api.get(
            repo_root + "/predictions/" + result["prediction_id"] + "/explanations", headers=actor
        )
        assert saved.json()[0]["result"]["raw_output"] == result["explanation"]["raw_output"]
        graph = api.post(repo_root + "/analysis/dependency-graph", headers=actor, json=comparison)
        assert graph.status_code == 200, graph.text
        assert graph.json()["head"]["tests_by_module"]["worker"] == ["tests.test_worker"]
        selection = api.post(
            repo_root + "/test-recommendations",
            headers=actor,
            json={
                **comparison,
                "budget_ms": 25,
            },
        )
        assert selection.status_code == 200, selection.text
        plan = selection.json()
        assert plan["estimated_selected_ms"] == plan["budget_ms"] == 25
        assert plan["selected"][0]["features"]["previous_duration_ms"] == 25
        assert plan["selected"][0]["features"]["observations"] == 1
        assert plan["selected"][0]["affected_modules"] == ["tests.test_worker", "worker"]
        with Session(migrated) as session:
            first_observed = (
                session.get(CIBuild, UUID(build_id)).updated_at,
                session.scalar(select(TestExecution.updated_at)),
            )
        second = api.post(path, headers=actor, json={})
        assert second.status_code == 202, second.text
        assert second.json()["id"] != first.json()["id"]
        assert work_once(migrated)
        report_two = api.get(second.headers["Location"], headers=actor)
        assert report_two.json()["result"]["requests"] < report["requests"]

    with Session(migrated) as session:
        repo = session.scalar(
            select(Repository).where(Repository.github_repository_id == remote_id)
        )
        assert set(repo.github_sync["cursors"]) == {"commits", "pulls", "workflows"}
        assert (
            len(session.scalars(select(Commit).where(Commit.repository_id == repo.id)).all()) == 1
        )
        build = session.scalar(select(CIBuild).where(CIBuild.repository_id == repo.id))
        assert build.commit_sha is None and build.github_run["head_sha"] == missing_sha
        assert build.test_import_state == "imported"
        pull = session.scalar(select(PullRequest).where(PullRequest.repository_id == repo.id))
        assert pull.state == "merged" and pull.github_files["files"][0]["patch"] == changed["patch"]
        executions = session.scalars(
            select(TestExecution).where(TestExecution.repository_id == repo.id)
        ).all()
        assert [(row.outcome, row.duration_ms) for row in executions] == [("failed", 25)]
        assert (build.updated_at, executions[0].updated_at) == first_observed


def test_github_app_credentials_are_tenant_and_repository_scoped(monkeypatch, tmp_path):
    import json

    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from backend.github.credentials import installation_client

    organization = uuid4()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "test.pem"
    key_file.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("GITHUB_APP_INSTALLATIONS", json.dumps({str(organization): [123]}))
    monkeypatch.setenv("GITHUB_APP_ID", "100")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_FILE", str(key_file))
    requests = []

    def endpoint(request):
        requests.append(request)
        if request.method == "POST":
            claims = jwt.decode(
                request.headers["Authorization"].split()[1],
                private_key.public_key(),
                algorithms=["RS256"],
                issuer="100",
            )
            assert claims["iss"] == "100"
            assert request.url.path == "/app/installations/123/access_tokens"
            payload = json.loads(request.content)
            assert payload["repository_ids"] == [400]
            assert set(payload["permissions"].values()) == {"read"}
            return httpx.Response(201, json={"token": "installation-access-token"})
        assert request.headers["Authorization"] == "Bearer installation-access-token"
        return httpx.Response(200, json={"private": True, "id": 400})

    with httpx.Client(transport=httpx.MockTransport(endpoint)) as http:
        with pytest.raises(GitHubError, match="installation_not_authorized"):
            installation_client(http, uuid4(), 123, repo_id=400)
        assert requests == []
        client = installation_client(http, organization, 123, repo_id=400)
        assert client.get("/repositories/400")["private"]
