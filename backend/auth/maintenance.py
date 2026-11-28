from sqlalchemy import delete, func

from backend.auth.models import LoginSession, OAuthAttempt, RateBucket, SessionToken
from backend.database.session import make_engine


def purge_expired():
    engine = make_engine()
    try:
        with engine.begin() as connection:
            connection.execute(delete(OAuthAttempt).where(OAuthAttempt.expires_at <= func.now()))
            connection.execute(delete(RateBucket).where(RateBucket.expires_at <= func.now()))
            connection.execute(
                delete(SessionToken).where(
                    SessionToken.kind == "access", SessionToken.expires_at <= func.now()
                )
            )
            # Refresh digests remain available for replay detection until the session expires.
            connection.execute(delete(LoginSession).where(LoginSession.expires_at <= func.now()))
    finally:
        engine.dispose()


if __name__ == "__main__":
    purge_expired()
