import hashlib
import secrets
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pwdlib import PasswordHash
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import (
    city_center_coordinates,
    validate_city,
)
from app.core.policy import Profile as SafetyProfile
from app.db.models import ApiToken, Profile, User
from app.db.session import get_db_session

router = APIRouter(prefix="/api/eval", tags=["eval"])
TOKEN_TTL = timedelta(days=60)
EVAL_DIETS = frozenset({"veg", "jain", "eggetarian", "nonveg"})
RATE_LIMIT_REQUESTS = 30
RATE_LIMIT_WINDOW_SECONDS = 60
_request_times: dict[str, deque[float]] = {}
_rate_limit_lock = Lock()
_last_rate_limit_sweep = 0.0
_password_hash = PasswordHash.recommended()


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str]
    city: str
    budget: int = Field(ge=0)


class EvalTokenResponse(BaseModel):
    token: str


def enforce_eval_rate_limit(client_ip: str | None) -> None:
    global _last_rate_limit_sweep
    now = time.monotonic()
    key = client_ip or "unknown"
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS

    with _rate_limit_lock:
        if now - _last_rate_limit_sweep >= RATE_LIMIT_WINDOW_SECONDS:
            for known_ip, requests in list(_request_times.items()):
                while requests and requests[0] <= cutoff:
                    requests.popleft()
                if not requests:
                    del _request_times[known_ip]
            _last_rate_limit_sweep = now

        bucket = _request_times.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            _request_times.pop(key, None)
            bucket = _request_times.setdefault(key, deque())
        if len(bucket) >= RATE_LIMIT_REQUESTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many eval token requests",
            )
        bucket.append(now)


@router.post("/token", response_model=EvalTokenResponse)
async def create_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> EvalTokenResponse:
    enforce_eval_rate_limit(request.client.host if request.client else None)

    try:
        city = validate_city(payload.city)
        if city is None:
            raise ValueError("invalid city")
        safe_profile = SafetyProfile(
            diet=payload.diet,
            allergens=payload.allergens,
            city=city,
            budget=payload.budget,
        )
        if safe_profile.diet not in EVAL_DIETS:
            raise ValueError("invalid diet")
        lat, lng = city_center_coordinates(city)
    except (ValidationError, ValueError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from None

    user_id = uuid4()
    user = User(
        id=user_id,
        email=f"eval-{user_id.hex}@eval.invalid",
        password_hash=_password_hash.hash(secrets.token_urlsafe(32)),
        is_eval=True,
    )
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    profile = Profile(
        user_id=user_id,
        diet=safe_profile.diet,
        allergens=safe_profile.allergens,
        city=city,
        lat=lat,
        lng=lng,
        budget=payload.budget,
    )
    api_token = ApiToken(
        token_hash=token_hash,
        user_id=user_id,
        expires_at=datetime.now(UTC) + TOKEN_TTL,
    )

    db.add(user)
    db.add(profile)
    db.add(api_token)
    await db.commit()
    return EvalTokenResponse(token=raw_token)
