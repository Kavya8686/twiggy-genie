from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.policy import validate_allergens, validate_city, validate_diet
from app.db.models import Profile, User
from app.db.session import get_db_session

router = APIRouter(prefix="/profile", tags=["profile"])


class ProfileUpdate(BaseModel):
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    address: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    budget: int | None = Field(default=None, ge=0)


class ProfileResponse(ProfileUpdate):
    pass


@router.get("", response_model=ProfileResponse)
async def get_profile(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileResponse:
    profile = await db.get(Profile, user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    return ProfileResponse.model_validate(profile, from_attributes=True)


@router.put("", response_model=ProfileResponse)
async def put_profile(
    update: ProfileUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileResponse:
    try:
        diet = validate_diet(update.diet)
        allergens = validate_allergens(update.allergens)
        city = validate_city(update.city)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from None

    profile = await db.get(Profile, user.id)
    if profile is None:
        profile = Profile(user_id=user.id)
        db.add(profile)

    supplied = update.model_fields_set
    if "diet" in supplied:
        profile.diet = diet
    if "allergens" in supplied:
        profile.allergens = allergens
    if "city" in supplied:
        profile.city = city
    if "address" in supplied:
        profile.address = update.address
    if "lat" in supplied:
        profile.lat = update.lat
    if "lng" in supplied:
        profile.lng = update.lng
    if "budget" in supplied:
        profile.budget = update.budget
    await db.commit()
    await db.refresh(profile)
    return ProfileResponse.model_validate(profile, from_attributes=True)
