"""Restaurant search and menu HTTP routes."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.policy import Profile
from app.core.search import (
    MenuResponse,
    SearchFilters,
    SearchResponse,
    city_exists,
    get_menu,
    search,
)
from app.db.session import get_db_session

router = APIRouter()


def current_time() -> datetime:
    return datetime.now(UTC)


def profile_from_query(
    diet: Annotated[str, Query()],
    city: Annotated[str, Query()],
    allergens: Annotated[list[str] | None, Query()] = None,
    budget: Annotated[float, Query(ge=0)] = 500,
) -> Profile:
    normalized_city = city.strip()
    if not normalized_city:
        raise HTTPException(status_code=422, detail="city must not be empty")

    try:
        return Profile(
            diet=diet,
            allergens=allergens or [],
            city=normalized_city,
            budget=budget,
        )
    except ValidationError as error:
        details = "; ".join(
            str(item.get("ctx", {}).get("error", item["msg"]))
            for item in error.errors()
        )
        raise HTTPException(status_code=422, detail=details) from error


async def _validate_city(profile: Profile, session: AsyncSession) -> None:
    if not await city_exists(profile.city, session):
        raise HTTPException(
            status_code=422,
            detail=f"Unknown city: {profile.city}",
        )


@router.get("/api/restaurants", response_model=SearchResponse)
async def list_restaurants(
    profile: Annotated[Profile, Depends(profile_from_query)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    now: Annotated[datetime, Depends(current_time)],
    text: Annotated[str | None, Query()] = None,
) -> SearchResponse:
    await _validate_city(profile, session)
    return await search(
        profile,
        SearchFilters(text=text),
        now,
        session=session,
    )


@router.get(
    "/api/restaurants/{restaurant_id}/menu",
    response_model=MenuResponse,
)
async def restaurant_menu(
    restaurant_id: str,
    profile: Annotated[Profile, Depends(profile_from_query)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    now: Annotated[datetime, Depends(current_time)],
) -> MenuResponse:
    await _validate_city(profile, session)
    response = await get_menu(
        profile,
        restaurant_id,
        now,
        session=session,
    )
    if response.restaurant_id is None:
        raise HTTPException(
            status_code=404,
            detail=response.reason or "Restaurant not found in the requested city.",
        )
    return response
