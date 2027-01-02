import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import eval as eval_api
from app.api.auth import get_user_and_profile_from_bearer
from app.api.eval import enforce_eval_rate_limit
from app.db.models import ApiToken, Profile, User
from app.db.session import get_db_session
from app.main import app


class MemorySession:
    def __init__(self) -> None:
        self.records: dict[tuple[type[Any], Any], Any] = {}
        self.added: list[Any] = []

    def add(self, instance: Any) -> None:
        self.added.append(instance)
        model = type(instance)
        if isinstance(instance, Profile):
            key = instance.user_id
        elif isinstance(instance, ApiToken):
            key = instance.token_hash
        else:
            key = instance.id
        self.records[(model, key)] = instance

    async def get(self, model: type[Any], key: Any) -> Any:
        return self.records.get((model, key))

    async def commit(self) -> None:
        pass


@pytest.fixture
def client_and_sessions():
    sessions: list[MemorySession] = []

    async def override_session():
        session = MemorySession()
        sessions.append(session)
        yield session

    app.dependency_overrides[get_db_session] = override_session
    with TestClient(app) as client:
        yield client, sessions
    app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_creates_user_and_profile(client_and_sessions, diet: str) -> None:
    client, sessions = client_and_sessions
    response = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": ["milk", "groundnuts", "eggs", "soybeans", "cashews"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )

    assert response.status_code == 200
    assert set(response.json()) == {"token"}
    session = sessions[0]
    user = next(record for record in session.added if isinstance(record, User))
    profile = next(record for record in session.added if isinstance(record, Profile))
    assert user.is_eval is True
    assert profile.diet == diet
    assert profile.allergens == ["dairy", "egg", "peanut", "soy", "tree_nut"]
    assert profile.city == "Bengaluru"
    assert (profile.lat, profile.lng) == (12.9716, 77.5946)
    assert profile.budget == 500
    token_record = next(
        record for record in session.added if isinstance(record, ApiToken)
    )
    assert token_record.token_hash == sha256(
        response.json()["token"].encode("utf-8")
    ).hexdigest()
    assert token_record.expires_at - datetime.now(UTC) > timedelta(days=59)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("diet", "paleo"),
        ("diet", "vegan"),
        ("city", "London"),
        ("budget", -1),
    ],
)
def test_eval_token_rejects_bad_input(
    client_and_sessions,
    field: str,
    value: str | int,
) -> None:
    client, sessions = client_and_sessions
    payload = {
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    }
    payload[field] = value

    response = client.post("/api/eval/token", json=payload)

    assert response.status_code == 422
    assert sessions[0].added == []


def test_eval_token_rejects_unknown_allergen(client_and_sessions) -> None:
    client, sessions = client_and_sessions

    response = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": ["sesame"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )

    assert response.status_code == 422
    assert sessions[0].added == []


def test_eval_token_calls_create_different_users_and_tokens(
    client_and_sessions,
) -> None:
    client, sessions = client_and_sessions
    payload = {
        "diet": "veg",
        "allergens": [],
        "city": "Pune",
        "budget": 500,
    }

    first = client.post("/api/eval/token", json=payload)
    second = client.post("/api/eval/token", json=payload)

    first_user = next(
        record for record in sessions[0].added if isinstance(record, User)
    )
    second_user = next(
        record for record in sessions[1].added if isinstance(record, User)
    )
    assert first.status_code == second.status_code == 200
    assert first_user.id != second_user.id
    assert first.json()["token"] != second.json()["token"]


def test_bearer_auth_rejects_missing_and_unknown_tokens() -> None:
    session = MemorySession()

    async def check() -> None:
        for token in (None, "unknown-token"):
            with pytest.raises(HTTPException) as error:
                await get_user_and_profile_from_bearer(token, session)
            assert error.value.status_code == 401

    asyncio.run(check())


def test_bearer_auth_rejects_expired_token() -> None:
    raw_token = "raw-token"
    user_id = uuid4()
    session = MemorySession()
    session.add(
        ApiToken(
            token_hash=sha256(raw_token.encode("utf-8")).hexdigest(),
            user_id=user_id,
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )

    async def check() -> None:
        with pytest.raises(HTTPException) as error:
            await get_user_and_profile_from_bearer(raw_token, session)
        assert error.value.status_code == 401

    asyncio.run(check())


def test_bearer_auth_returns_user_and_profile_for_valid_token() -> None:
    raw_token = "raw-token"
    user_id = uuid4()
    session = MemorySession()
    user = User(id=user_id, email="eval@example.invalid", password_hash="unused")
    profile = Profile(user_id=user_id, diet="veg")
    session.add(
        ApiToken(
            token_hash=sha256(raw_token.encode("utf-8")).hexdigest(),
            user_id=user_id,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    session.add(user)
    session.add(profile)

    async def check() -> None:
        authenticated_user, authenticated_profile = (
            await get_user_and_profile_from_bearer(raw_token, session)
        )
        assert authenticated_user is user
        assert authenticated_profile is profile

    asyncio.run(check())


def test_bearer_auth_rejects_revoked_token() -> None:
    raw_token = "raw-token"
    session = MemorySession()
    session.add(
        ApiToken(
            token_hash=sha256(raw_token.encode("utf-8")).hexdigest(),
            user_id=uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=1),
            revoked_at=datetime.now(UTC),
        )
    )

    async def check() -> None:
        with pytest.raises(HTTPException) as error:
            await get_user_and_profile_from_bearer(raw_token, session)
        assert error.value.status_code == 401

    asyncio.run(check())


def test_eval_rate_limit_allows_30_and_rejects_31st() -> None:
    client_ip = "192.0.2.1"
    for _ in range(30):
        enforce_eval_rate_limit(client_ip)
    try:
        with pytest.raises(HTTPException) as error:
            enforce_eval_rate_limit(client_ip)
        assert error.value.status_code == 429
    finally:
        eval_api._request_times.pop(client_ip, None)
