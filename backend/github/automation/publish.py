"""Publish neutral, advisory GitHub summaries with durable write checkpoints."""

import os
from urllib.parse import urlencode, urlsplit

from backend.github.automation.queue import update
from backend.github.client import GitHubError
from backend.github.credentials import installation_client

CHECK_NAME = "CodePulse AI / Advisory analysis"


def dashboard_url(job):
    origin = urlsplit(os.getenv("CODEPULSE_PUBLIC_URL", ""))
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.username
        or origin.password
        or origin.path not in {"", "/"}
        or origin.query
        or origin.fragment
    ):
        raise GitHubError("dashboard_origin_not_configured")
    query = urlencode(
        {
            "org": job["organization_id"],
            "repo": job["repository_id"],
            "delivery": job["id"],
        }
    )
    return f"https://{origin.netloc}/automation?{query}"


def comments_enabled(repo):
    return str(repo.github_repository_id) in {
        item.strip() for item in os.getenv("CODEPULSE_GITHUB_COMMENT_REPOSITORIES", "").split(",")
    }


def summary(job):
    result = job["result"]
    risk = result["prediction"]
    impact = (result["dependency_impact"] or {}).get("head")
    selection = result["test_recommendations"]
    lines = ["CodePulse AI provides experimental evidence for human review."]
    if risk["status"] == "ok":
        lines.append(
            f"CI failure probability: **{risk['failure_probability']:.1%}** "
            f"(experimental model `{risk['model_version']}`)."
        )
    else:
        lines.append(f"CI prediction unavailable: `{risk['reason']}`.")
    if impact is not None:
        lines.append(
            f"Static impact: {len(impact['changed'])} changed and "
            f"{len(impact['affected'])} affected Python modules."
        )
    if selection is not None:
        lines.append(
            f"Recommended tests: {len(selection['selected'])}. "
            f"Estimated runtime: {selection['estimated_selected_ms']} ms "
            f"of the {selection['budget_ms']} ms budget."
        )
    if result["limitations"]:
        lines.append("Analysis limitations: " + ", ".join(result["limitations"]) + ".")
    lines.append(f"[Open detailed CodePulse report]({dashboard_url(job)})")
    return "\n\n".join(lines)


def record(connection, job, **progress):
    update(connection, job, publication=job["publication"] | progress)


def create(connection, job, client, path, key, payload):
    marker = f"{key}_attempted"
    record(connection, job, **{marker: True})
    try:
        response, _ = client.request("POST", path, payload=payload, cache=False)
    except GitHubError as error:
        # A positive throttle response means the request was rejected. Other
        # ambiguous results are reconciled through a read before any retry.
        if error.code == "rate_limited":
            record(connection, job, **{marker: False})
        raise
    if not isinstance(response, dict) or type(response.get("id")) is not int:
        raise GitHubError("publication_unconfirmed")
    record(connection, job, **{key: response["id"]})


def publish(connection, job, repo, http):
    base = f"/repos/{job['result']['github_full_name']}"
    message = summary(job)
    if not job["publication"].get("check_id"):
        checks = installation_client(
            http,
            repo.organization_id,
            job["installation_number"],
            repo_id=repo.github_repository_id,
            permissions={"checks": "write"},
            budget=15,
        )
        if job["publication"].get("check_id_attempted"):
            app = str(os.getenv("GITHUB_APP_ID", ""))
            for check in checks.pages(
                base + f"/commits/{job['head_sha']}/check-runs",
                key="check_runs",
                check_name=CHECK_NAME,
                filter="all",
            ):
                if (
                    check.get("external_id") == str(job["id"])
                    and str((check.get("app") or {}).get("id")) == app
                    and type(check.get("id")) is int
                ):
                    record(connection, job, check_id=check["id"])
                    break
            else:
                raise GitHubError("publication_unconfirmed")
        else:
            create(
                connection,
                job,
                checks,
                base + "/check-runs",
                "check_id",
                {
                    "name": CHECK_NAME,
                    "head_sha": job["head_sha"],
                    "external_id": str(job["id"]),
                    "details_url": dashboard_url(job),
                    "status": "completed",
                    "conclusion": "neutral",
                    "output": {"title": "CodePulse AI advisory report", "summary": message},
                },
            )

    if not job["pull_number"] or not comments_enabled(repo) or job["publication"].get("comment_id"):
        return
    comments = installation_client(
        http,
        repo.organization_id,
        job["installation_number"],
        repo_id=repo.github_repository_id,
        permissions={"pull_requests": "write"},
        budget=15,
    )
    endpoint = base + f"/issues/{job['pull_number']}/comments"
    marker = f"<!-- codepulse:{job['id']} -->"
    if job["publication"].get("comment_id_attempted"):
        app = str(os.getenv("GITHUB_APP_ID", ""))
        for comment in comments.pages(endpoint):
            if (
                marker in (comment.get("body") or "")
                and str((comment.get("performed_via_github_app") or {}).get("id")) == app
                and type(comment.get("id")) is int
            ):
                record(connection, job, comment_id=comment["id"])
                return
        raise GitHubError("publication_unconfirmed")
    create(connection, job, comments, endpoint, "comment_id", {"body": marker + "\n" + message})
