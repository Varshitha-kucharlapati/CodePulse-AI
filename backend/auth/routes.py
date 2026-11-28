from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from backend.api.errors import problem
from backend.auth.core import (
    PASSWORDS,
    REFRESH_COOKIE,
    Authenticated,
    audit,
    auth_session,
    authenticate,
    begin_login,
    check_password,
    clear_refresh,
    hash_password,
    issue,
    locked_refresh,
    now,
    rate_limit,
    require_origin,
    set_refresh,
)
from backend.auth.models import LoginSession, PasswordCredential
from backend.database.models import User

router = APIRouter(prefix="/auth", tags=["authentication"])
Actor = Annotated[Authenticated, Depends(authenticate)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]
LoginPassword = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class LoginInput(BaseModel):
    email: EmailStr
    password: LoginPassword


class RegisterInput(BaseModel):
    email: EmailStr
    display_name: DisplayName
    password: Password


class ProfileInput(BaseModel):
    display_name: DisplayName


class PasswordInput(BaseModel):
    current_password: LoginPassword
    new_password: Password


class UserProfile(BaseModel):
    id: UUID
    email: EmailStr
    display_name: str
    github_connected: bool


class TokenResponse(BaseModel):
    access_token: str
    user_id: UUID
    token_type: Literal["bearer"]


def profile(user: User):
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "github_connected": user.github_user_id is not None,
    }


@router.get("/options", response_model=dict[str, bool])
def options(request: Request):
    return {"github": request.app.state.auth_settings.github_enabled}


@router.post("/register", status_code=201, response_model=TokenResponse)
def register(payload: RegisterInput, request: Request, response: Response):
    require_origin(request)
    email = payload.email.lower()
    rate_limit(request, "register", 15, identity=email)
    password_hash = hash_password(payload.password)
    try:
        with auth_session(request.app.state.auth_engine) as session:
            user = User(email=email, display_name=payload.display_name)
            session.add(user)
            session.flush()
            session.add(PasswordCredential(user_id=user.id, password_hash=password_hash))
            tokens = begin_login(session, user.id)
            audit(session, "auth.registered", user.id)
    except IntegrityError as exc:
        raise HTTPException(409, "Account could not be registered") from exc
    set_refresh(response, request.app.state.auth_settings, tokens)
    return {"access_token": tokens.access, "user_id": tokens.user_id, "token_type": "bearer"}


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginInput, request: Request, response: Response):
    require_origin(request)
    email = payload.email.lower()
    rate_limit(request, "login", 40, identity=email)
    tokens = None
    with auth_session(request.app.state.auth_engine) as session:
        user_id = session.scalar(select(User.id).where(func.lower(User.email) == email))
        credential = (
            session.get(PasswordCredential, user_id, with_for_update=True) if user_id else None
        )
        if check_password(credential.password_hash if credential else None, payload.password):
            if PASSWORDS.check_needs_rehash(credential.password_hash):
                credential.password_hash = hash_password(payload.password)
            tokens = begin_login(session, user_id)
            audit(session, "auth.login", user_id)
        else:
            audit(session, "auth.login_failed", user_id)
    if tokens is None:
        raise HTTPException(401, "Invalid email or password")
    set_refresh(response, request.app.state.auth_settings, tokens)
    return {"access_token": tokens.access, "user_id": tokens.user_id, "token_type": "bearer"}


@router.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response):
    require_origin(request)
    raw = request.cookies.get(REFRESH_COOKIE, "")
    if not raw:
        raise HTTPException(401, "Session expired")
    rate_limit(request, "refresh", 180)
    tokens = None
    with auth_session(request.app.state.auth_engine) as session:
        login_session, existing = locked_refresh(session, raw)
        timestamp = now()
        if (
            login_session
            and login_session.revoked_at is None
            and login_session.expires_at > timestamp
        ):
            if existing.consumed_at:
                login_session.revoked_at = timestamp
                audit(session, "auth.refresh_replayed", login_session.user_id)
            elif existing.expires_at > timestamp:
                existing.consumed_at = timestamp
                tokens = issue(session, login_session)
    if tokens is None:
        expired = problem(request, 401, code="session_expired", detail="Session expired")
        clear_refresh(expired, request.app.state.auth_settings)
        return expired
    set_refresh(response, request.app.state.auth_settings, tokens)
    return {"access_token": tokens.access, "user_id": tokens.user_id, "token_type": "bearer"}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    require_origin(request)
    raw = request.cookies.get(REFRESH_COOKIE, "")
    if raw or request.headers.get("authorization"):
        rate_limit(request, "logout", 120)
    actor = None
    if request.headers.get("authorization"):
        try:
            actor = authenticate(request)
        except HTTPException as error:
            if error.status_code != 401:
                raise
    with auth_session(request.app.state.auth_engine) as session:
        login_session, _ = locked_refresh(session, raw)
        if login_session is None and actor is not None:
            login_session = session.get(LoginSession, actor.session_id, with_for_update=True)
        if login_session and login_session.revoked_at is None:
            login_session.revoked_at = now()
            audit(session, "auth.logout", login_session.user_id)
    clear_refresh(response, request.app.state.auth_settings)


@router.get("/me", response_model=UserProfile)
def get_profile(request: Request, actor: Actor):
    with auth_session(request.app.state.auth_engine) as session:
        return profile(session.get(User, actor.user_id))


@router.patch("/me", response_model=UserProfile)
def update_profile(payload: ProfileInput, request: Request, actor: Actor):
    with auth_session(request.app.state.auth_engine) as session:
        user = session.get(User, actor.user_id)
        user.display_name = payload.display_name
        audit(session, "auth.profile_updated", actor.user_id)
        return profile(user)


@router.post("/password", status_code=204)
def change_password(payload: PasswordInput, request: Request, response: Response, actor: Actor):
    rate_limit(request, "password", 15, identity=str(actor.user_id))
    with auth_session(request.app.state.auth_engine) as session:
        credential = session.get(PasswordCredential, actor.user_id, with_for_update=True)
        if not check_password(
            credential.password_hash if credential else None, payload.current_password
        ):
            raise HTTPException(403, "Current password is incorrect")
        credential.password_hash = hash_password(payload.new_password)
        session.execute(
            update(LoginSession)
            .where(LoginSession.user_id == actor.user_id, LoginSession.revoked_at.is_(None))
            .values(revoked_at=now())
        )
        audit(session, "auth.password_changed", actor.user_id)
    clear_refresh(response, request.app.state.auth_settings)
