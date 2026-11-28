import base64
import hashlib
from datetime import timedelta
from urllib.parse import urlencode

import httpx
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from backend.auth.core import (
    OAUTH_COOKIE,
    Settings,
    audit,
    auth_session,
    begin_login,
    digest,
    new_token,
    now,
    rate_limit,
    set_refresh,
)
from backend.auth.models import OAuthAttempt
from backend.database.models import User

router = APIRouter(prefix="/auth/github", tags=["authentication"])
OAUTH_PATH = "/api/auth/github"


class OAuthError(Exception):
    pass


def github_identity(settings: Settings, code: str, verifier: str):
    with httpx.Client(timeout=8.0, trust_env=False, follow_redirects=False) as client:
        exchange = client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_id,
                "client_secret": settings.github_secret,
                "code": code,
                "redirect_uri": settings.callback,
                "code_verifier": verifier,
            },
        )
        exchange.raise_for_status()
        token = exchange.json().get("access_token")
        if not isinstance(token, str) or not token:
            raise OAuthError
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        user = client.get("https://api.github.com/user", headers=headers)
        user.raise_for_status()
        info = user.json()
        email_response = client.get(
            "https://api.github.com/user/emails", headers=headers, params={"per_page": 100}
        )
        email_response.raise_for_status()
        email = next(
            (
                entry["email"]
                for entry in email_response.json()
                if entry.get("primary") and entry.get("verified")
            ),
            None,
        )
        if type(info.get("id")) is not int or not 0 < info["id"] < 2**63 or not email:
            raise OAuthError
        try:
            normalized = validate_email(email, check_deliverability=False).normalized.lower()
        except EmailNotValidError as exc:
            raise OAuthError from exc
        name = str(info.get("name") or info.get("login") or "GitHub user").strip()
        return info["id"], normalized, name[:200] or "GitHub user"


@router.get("/start", status_code=307, response_class=RedirectResponse)
def start(request: Request):
    settings = request.app.state.auth_settings
    if not settings.github_enabled:
        raise HTTPException(503, "GitHub sign-in is unavailable")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Start GitHub sign-in from CodePulse")
    rate_limit(request, "github_start", 30)
    state, browser, verifier = new_token(), new_token(), new_token()
    with auth_session(request.app.state.auth_engine) as session:
        session.add(
            OAuthAttempt(
                state_digest=digest(state),
                browser_digest=digest(browser),
                verifier=verifier,
                expires_at=now() + timedelta(minutes=10),
            )
        )
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    response = RedirectResponse(
        "https://github.com/login/oauth/authorize?"
        + urlencode(
            {
                "client_id": settings.github_id,
                "redirect_uri": settings.callback,
                "scope": "user:email",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    )
    response.set_cookie(
        OAUTH_COOKIE,
        browser,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=600,
        path=OAUTH_PATH,
    )
    return response


@router.get("/callback", status_code=303, response_class=RedirectResponse)
def callback(request: Request, state: str = "", code: str = ""):
    settings = request.app.state.auth_settings
    rate_limit(request, "github_callback", 30)
    browser = request.cookies.get(OAUTH_COOKIE, "")
    response = RedirectResponse("/login?github=failed", status_code=303)
    response.delete_cookie(
        OAUTH_COOKIE, path=OAUTH_PATH, secure=settings.secure_cookies, httponly=True, samesite="lax"
    )
    with auth_session(request.app.state.auth_engine) as session:
        verifier = (
            session.scalar(
                delete(OAuthAttempt)
                .where(
                    OAuthAttempt.state_digest == digest(state),
                    OAuthAttempt.browser_digest == digest(browser),
                    OAuthAttempt.expires_at > now(),
                )
                .returning(OAuthAttempt.verifier)
            )
            if len(state) == len(browser) == 43
            else None
        )

    if not verifier or not 0 < len(code) <= 512 or not settings.github_enabled:
        with auth_session(request.app.state.auth_engine) as session:
            audit(session, "auth.github_failed")
        return response
    try:
        github_id, email, name = github_identity(settings, code, verifier)
        with auth_session(request.app.state.auth_engine) as session:
            user = session.scalar(select(User).where(User.github_user_id == github_id))
            if user is None:
                if session.scalar(select(User.id).where(func.lower(User.email) == email)):
                    raise OAuthError
                user = User(email=email, display_name=name, github_user_id=github_id)
                session.add(user)
                session.flush()
            tokens = begin_login(session, user.id)
            audit(session, "auth.github_login", user.id)
    except (
        OAuthError,
        httpx.HTTPError,
        IntegrityError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        with auth_session(request.app.state.auth_engine) as session:
            audit(session, "auth.github_failed")
        return response
    response.headers["location"] = "/profile"
    set_refresh(response, settings, tokens)
    return response
