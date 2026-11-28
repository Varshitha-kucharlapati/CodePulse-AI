"""Worker entry point for GitHub webhook deliveries."""

import logging

from backend.github.automation.analysis import bound_repository, run_analysis
from backend.github.automation.publish import dashboard_url, publish
from backend.github.automation.queue import MAX_ATTEMPTS, claim, release, stop_or_retry, update
from backend.github.client import GitHubError, make_http
from backend.github.credentials import installation_client

logger = logging.getLogger("codepulse.github.automation")


def work_once(engine):
    with engine.connect() as connection:
        try:
            job = claim(connection)
        except BaseException:
            connection.invalidate()
            raise
        if job is None:
            return False
        try:
            if job["attempts"] > MAX_ATTEMPTS:
                update(connection, job, status="failed", error_code="worker_interrupted")
                return True
            try:
                dashboard_url(job)
                repo = bound_repository(engine, job)
                with make_http() as http:
                    if job["result"] is None:
                        client = installation_client(
                            http,
                            repo.organization_id,
                            job["installation_number"],
                            repo_id=repo.github_repository_id,
                            permissions={"contents": "read", "actions": "read"},
                            budget=28,
                        )
                        run_analysis(connection, engine, repo, job, client)
                    repo = bound_repository(engine, job)
                    publish(connection, job, repo, http)
                update(connection, job, status="succeeded", error_code=None)
            except GitHubError as error:
                stop_or_retry(connection, job, error)
            except Exception as error:
                logger.error(
                    "Delivery processing failed", extra={"error_type": type(error).__name__}
                )
                update(connection, job, status="failed", error_code="analysis_failed")
            return True
        finally:
            release(connection, job)
