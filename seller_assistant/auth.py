"""Who is calling.

The browser gets a short-lived token from Deligo's `GET /api/seller-assistant/token`, which
reads the NextAuth session on the server, looks up the seller profile and signs
{sub, role, seller_id} with SELLER_ASSISTANT_JWT_SECRET (audience deligo-seller-assistant).
Every request must carry it as `Authorization: Bearer <token>`. Nothing in the request body
is used to decide who the seller is.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import jwt
from fastapi import Depends, Header, HTTPException, status

from .config import Settings, get_settings

ROLES = {"seller", "admin"}


@dataclass(frozen=True)
class Caller:
    sub: str  # User _id
    role: str  # seller | admin
    seller_id: Optional[str] = None  # SellerProfile _id, always set for sellers

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class InvalidToken(Exception):
    pass


def decode_token(token: str, settings: Settings) -> Caller:
    if not settings.seller_assistant_jwt_secret:
        raise InvalidToken("SELLER_ASSISTANT_JWT_SECRET is not configured")
    try:
        claims = jwt.decode(
            token,
            settings.seller_assistant_jwt_secret,
            algorithms=["HS256"],
            audience=settings.seller_assistant_jwt_audience,
            issuer=settings.seller_assistant_jwt_issuer,
            options={"require": ["exp", "iat", "sub", "role"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidToken(str(exc)) from exc
    sub, role, seller_id = claims.get("sub"), claims.get("role"), claims.get("seller_id")
    if not isinstance(sub, str) or not sub or not isinstance(role, str):
        raise InvalidToken("bad claims")
    if role == "seller" and not seller_id:
        raise InvalidToken("seller token without seller_id")
    return Caller(sub=sub, role=role, seller_id=seller_id if role == "seller" else None)


def current_caller(
    authorization: Optional[str] = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> Caller:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        caller = decode_token(authorization[7:].strip(), settings)
    except InvalidToken:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"})
    if caller.role not in ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sellers only")
    return caller


def require_admin(caller: Caller = Depends(current_caller)) -> Caller:
    if not caller.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return caller


def mint_token(*, sub: str, role: str, secret: str, seller_id: Optional[str] = None,
               ttl_seconds: int = 600, issuer: str = "deligo",
               audience: str = "deligo-seller-assistant") -> str:
    """Same claims Deligo's /api/seller-assistant/token issues. Used by tests and
    `python -m seller_assistant.devtoken`."""
    now = int(time.time())
    claims = {"iss": issuer, "aud": audience, "iat": now, "exp": now + ttl_seconds,
              "sub": sub, "role": role}
    if seller_id:
        claims["seller_id"] = seller_id
    return jwt.encode(claims, secret, algorithm="HS256")
