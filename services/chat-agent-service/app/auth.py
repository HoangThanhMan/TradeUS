"""Who is asking: the access tokens user-service signs, checked like the gateway does."""

from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Header, HTTPException, status

from app.config import settings


def require_secret() -> None:
    """Refuse to start without a real secret, like the NestJS services."""
    secret = settings.jwt_secret.strip()
    if not secret or secret.startswith("CHANGE_ME"):
        raise RuntimeError("JWT_SECRET is not set, or still holds the example value")


def current_user(authorization: Annotated[str | None, Header()] = None) -> str:
    """The id of the signed-in user; 401 for everybody else."""
    scheme, _, token = (authorization or "").partition(" ")
    try:
        if scheme.lower() != "bearer":
            raise jwt.InvalidTokenError("no bearer token")
        claims = jwt.decode(
            token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp"]}
        )
        user_id = claims.get("userId")
        # A refresh token has the same signature but no e-mail address.
        if not isinstance(user_id, str) or not user_id or not claims.get("email"):
            raise jwt.InvalidTokenError("not an access token")
    except jwt.InvalidTokenError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in to use the assistant.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    return user_id
