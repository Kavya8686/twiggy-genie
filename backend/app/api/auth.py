from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pwdlib import PasswordHash
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Profile, User
from app.db.session import get_db_session

router = APIRouter(prefix="/auth", tags=["auth"])
password_hash = PasswordHash.recommended()
COOKIE_NAME = "twiggy_session"
COOKIE_MAX_AGE = 60 * 60 * 24 * 7


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class AuthResponse(BaseModel):
    id: UUID
    email: str


def _secure_cookie() -> bool:
    return settings.environment.strip().casefold() in {"production", "prod"}


def _create_token(user_id: UUID) -> str:
    if not settings.jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication is not configured",
        )
    expires = datetime.now(UTC) + timedelta(seconds=COOKIE_MAX_AGE)
    return jwt.encode(
        {"sub": str(user_id), "exp": expires},
        settings.jwt_secret,
        algorithm="HS256",
    )


def _set_session_cookie(response: Response, user_id: UUID) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=_create_token(user_id),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_secure_cookie(),
    )


@router.post(
    "/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED
)
async def signup(
    credentials: Credentials,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthResponse:
    email = str(credentials.email).strip().lower()
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = User(
        email=email,
        password_hash=password_hash.hash(credentials.password),
        is_eval=False,
    )
    db.add(user)
    await db.flush()
    db.add(Profile(user_id=user.id))
    await db.commit()
    _set_session_cookie(response, user.id)
    return AuthResponse(id=user.id, email=user.email)


@router.post("/login", response_model=AuthResponse)
async def login(
    credentials: Credentials,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthResponse:
    email = str(credentials.email).strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password",
    )
    if user is None or not password_hash.verify(
        credentials.password, user.password_hash
    ):
        raise invalid

    _set_session_cookie(response, user.id)
    return AuthResponse(id=user.id, email=user.email)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=_secure_cookie(),
    )


async def get_current_user(
    twiggy_session: Annotated[
        str | None,
        Cookie(alias=COOKIE_NAME),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    if twiggy_session is None or not settings.jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )
    try:
        payload = jwt.decode(
            twiggy_session,
            settings.jwt_secret,
            algorithms=["HS256"],
        )
        user_id = UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        ) from None

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return user
