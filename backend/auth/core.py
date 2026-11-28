import hashlib
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.auth.models import AuthEvent, LoginSession, RateBucket, SessionToken
from backend.config import secret

ACCESS_TTL = timedelta(minutes=10)
REFRESH_TTL = timedelta(days=7)
SESSION_TTL = timedelta(days=30)
REFRESH_COOKIE = "codepulse_refresh"
OAUTH_COOKIE = "codepulse_oauth"
PASSWORDS = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
PASSWORD_WORKERS = BoundedSemaphore(4)
DUMMY_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))


@dataclass(frozen=True)
class Settings:
    origin: str
    secure_cookies: bool
    github_id: str
    github_secret: str

    @classmethod
    def load(cls):
        origin = os.getenv(
            "AUTH_PUBLIC_ORIGIN", f"http://localhost:{os.getenv('WEB_PORT', '5173')}"
        ).rstrip("/")
        parsed = urlsplit(origin)
        port = parsed.port
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or port == 0
            or (
                parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ValueError("AUTH_PUBLIC_ORIGIN must be an HTTPS origin or local HTTP origin")
        if os.getenv("CODEPULSE_ENV") == "production":
            password = secret("POSTGRES_PASSWORD")
            if parsed.scheme != "https" or not password or password == "codepulse_dev":
                raise ValueError(
                    "Production requires HTTPS and a deployment-supplied database secret"
                )
        return cls(
            origin,
            parsed.scheme == "https",
            os.getenv("GITHUB_OAUTH_CLIENT_ID", ""),
            os.getenv("GITHUB_OAUTH_CLIENT_SECRET", ""),
        )

    @property
    def github_enabled(self):
        return bool(self.github_id and self.github_secret)

    @property
    def callback(self):
        return self.origin + "/api/auth/github/callback"


def now() -> datetime:
    return datetime.now(UTC)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_password(password: str) -> str:
    with PASSWORD_WORKERS:
        return PASSWORDS.hash(password)


def check_password(password_hash: str | None, password: str) -> bool:
    try:
        with PASSWORD_WORKERS:
            verified = PASSWORDS.verify(password_hash or DUMMY_HASH, password)
        return verified and password_hash is not None
    except VerificationError:
        return False


@contextmanager
def auth_session(engine: Engine) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text("SET LOCAL ROLE codepulse_auth"))
        yield session


def rate_limit(request: Request, action: str, limit: int, *, identity: str | None = None):
    timestamp = int(now().timestamp())
    window = 300
    expires = datetime.fromtimestamp((timestamp // window + 1) * window, UTC)
    peer = request.client.host if request.client else "unknown"
    keys = [(f"{action}:ip", peer, limit)]
    if identity is not None:
        keys.append((f"{action}:account", identity, min(limit, 10)))
    exceeded = False
    with auth_session(request.app.state.auth_engine) as session:
        for scope, value, ceiling in keys:
            key = f"{scope}:{digest(value)}"
            statement = insert(RateBucket).values(key=key, hits=1, expires_at=expires)
            hits = session.scalar(
                statement.on_conflict_do_update(
                    index_elements=[RateBucket.key],
                    set_={
                        "hits": text(
                            "CASE WHEN auth_rate_buckets.expires_at < excluded.expires_at "
                            "THEN 1 ELSE LEAST(auth_rate_buckets.hits + 1, 1000000) END"
                        ),
                        "expires_at": expires,
                    },
                ).returning(RateBucket.hits)
            )
            exceeded |= hits > ceiling
            if exceeded:
                break
    if exceeded:
        raise HTTPException(
            429,
            "Too many requests",
            headers={"Retry-After": str(max(1, int(expires.timestamp()) - timestamp))},
        )


def require_origin(request: Request):
    if request.headers.get("origin") != request.app.state.auth_settings.origin:
        raise HTTPException(403, "Request origin is not allowed")


def audit(session: Session, event: str, user_id=None, organization_id=None, subject_id=None):
    session.add(
        AuthEvent(
            event=event, user_id=user_id, organization_id=organization_id, subject_id=subject_id
        )
    )


@dataclass(frozen=True)
class Authenticated:
    user_id: UUID
    session_id: UUID


def authenticate(
    request: Request,
    _credential: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(HTTPBearer(auto_error=False, bearerFormat="opaque")),
    ] = None,
) -> Authenticated:
    header = request.headers.get("authorization", "")
    prefix, _, token = header.partition(" ")
    if prefix.lower() != "bearer" or not 40 <= len(token) <= 100:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    with auth_session(request.app.state.auth_engine) as session:
        timestamp = now()
        login = session.scalar(
            select(LoginSession)
            .join(SessionToken, LoginSession.id == SessionToken.session_id)
            .where(
                SessionToken.digest == digest(token),
                SessionToken.kind == "access",
                SessionToken.expires_at > timestamp,
                LoginSession.expires_at > timestamp,
                LoginSession.revoked_at.is_(None),
            )
        )
        if login is None:
            raise HTTPException(
                401, "Authentication required", headers={"WWW-Authenticate": "Bearer"}
            )
        return Authenticated(login.user_id, login.id)


@dataclass(frozen=True)
class Tokens:
    access: str
    user_id: UUID
    refresh: str
    refresh_expires: datetime


def issue(session: Session, login: LoginSession) -> Tokens:
    timestamp = now()
    access, refresh = new_token(), new_token()
    refresh_expires = min(timestamp + REFRESH_TTL, login.expires_at)
    session.add_all(
        [
            SessionToken(
                digest=digest(access),
                session_id=login.id,
                kind="access",
                expires_at=min(timestamp + ACCESS_TTL, login.expires_at),
            ),
            SessionToken(
                digest=digest(refresh),
                session_id=login.id,
                kind="refresh",
                expires_at=refresh_expires,
            ),
        ]
    )
    return Tokens(access, login.user_id, refresh, refresh_expires)


def begin_login(session: Session, user_id: UUID) -> Tokens:
    login = LoginSession(user_id=user_id, expires_at=now() + SESSION_TTL)
    session.add(login)
    session.flush()
    return issue(session, login)


def locked_refresh(session: Session, raw_token: str):
    if not 40 <= len(raw_token) <= 100:
        return None, None
    token = session.get(SessionToken, digest(raw_token))
    if token is None or token.kind != "refresh":
        return None, None
    login = session.get(LoginSession, token.session_id, with_for_update=True)
    if login is None:
        return None, None
    session.refresh(token)
    return login, token


REFRESH_PATHS = ("/api/auth", "/api/v1/auth")


def set_refresh(response: Response, settings: Settings, tokens: Tokens):
    for path in REFRESH_PATHS:
        response.set_cookie(
            REFRESH_COOKIE,
            tokens.refresh,
            httponly=True,
            secure=settings.secure_cookies,
            samesite="strict",
            path=path,
            max_age=max(0, int((tokens.refresh_expires - now()).total_seconds())),
        )


def clear_refresh(response: Response, settings: Settings):
    for path in REFRESH_PATHS:
        response.delete_cookie(
            REFRESH_COOKIE,
            path=path,
            secure=settings.secure_cookies,
            httponly=True,
            samesite="strict",
        )
