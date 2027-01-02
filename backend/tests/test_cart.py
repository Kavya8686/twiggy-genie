from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_loop import configure_event_loop_policy
from app.db.models import Cart, CartItem, Dish, Profile, User
from app.db.session import async_session_factory
from app.services.cart import add_to_cart, view_cart

TEST_NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def anyio_backend() -> str:
    configure_event_loop_policy()
    return "asyncio"


@pytest.fixture
async def cart_context(
    anyio_backend: str,
) -> AsyncIterator[tuple[AsyncSession, Callable[..., Any]]]:
    async with async_session_factory() as db:
        user_ids: list[UUID] = []

        async def create_user(
            *,
            diet: str = "nonveg",
            allergens: list[str] | None = None,
            city: str = "Bengaluru",
        ) -> User:
            user_id = uuid4()
            user_ids.append(user_id)
            user = User(
                id=user_id,
                email=f"cart-test-{user_id.hex}@example.invalid",
                password_hash="test-only",
                is_eval=True,
            )
            db.add(user)
            await db.flush()
            db.add(
                Profile(
                    user_id=user_id,
                    diet=diet,
                    allergens=allergens or [],
                    city=city,
                    budget=500,
                )
            )
            await db.commit()
            return user

        try:
            yield db, create_user
        finally:
            await db.rollback()
            for user_id in user_ids:
                await db.execute(delete(User).where(User.id == user_id))
            await db.commit()


@pytest.mark.anyio
async def test_cart_refuses_dish_with_profile_allergen(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user(allergens=["peanut"])

    with pytest.raises(ValueError, match="allergen"):
        await add_to_cart(user, "D0010", 1, False, db, now=TEST_NOW)

    assert (await view_cart(user, db, now=TEST_NOW)).items == []


@pytest.mark.anyio
async def test_cart_refuses_dish_incompatible_with_diet(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user(diet="veg")

    with pytest.raises(ValueError, match="vegetarian"):
        await add_to_cart(user, "D0002", 1, False, db, now=TEST_NOW)

    assert (await view_cart(user, db, now=TEST_NOW)).items == []


@pytest.mark.anyio
async def test_cart_refuses_closed_restaurant_r013(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user()

    with pytest.raises(ValueError, match="marked closed"):
        await add_to_cart(user, "D0301", 1, False, db, now=TEST_NOW)

    assert (await view_cart(user, db, now=TEST_NOW)).items == []


@pytest.mark.anyio
async def test_cart_rejects_other_restaurant_until_replaced(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user()

    first = await add_to_cart(user, "D0001", 2, False, db, now=TEST_NOW)
    with pytest.raises(ValueError, match="another restaurant"):
        await add_to_cart(user, "D0151", 1, False, db, now=TEST_NOW)

    replaced = await add_to_cart(user, "D0151", 1, True, db, now=TEST_NOW)

    assert first.version == 1
    assert replaced.version == 2
    assert replaced.restaurant_id == "R007"
    assert [(item.dish_id, item.quantity) for item in replaced.items] == [
        ("D0151", 1)
    ]


@pytest.mark.anyio
async def test_cart_quantity_limits_and_zero_removal(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user()

    cart = await add_to_cart(user, "D0001", 20, False, db, now=TEST_NOW)
    with pytest.raises(ValueError, match="cannot exceed 20"):
        await add_to_cart(user, "D0001", 21, False, db, now=TEST_NOW)
    with pytest.raises(ValueError, match="cannot be negative"):
        await add_to_cart(user, "D0001", -1, False, db, now=TEST_NOW)
    updated = await add_to_cart(user, "D0001", 5, False, db, now=TEST_NOW)
    removed = await add_to_cart(user, "D0001", 0, False, db, now=TEST_NOW)

    assert cart.items[0].quantity == 20
    assert cart.version == 1
    assert updated.items[0].quantity == 5
    assert updated.version == 2
    assert removed.version == 3
    assert removed.items == []
    assert removed.total == 0


@pytest.mark.anyio
async def test_users_cannot_view_each_others_carts(cart_context) -> None:
    db, create_user = cart_context
    owner = await create_user()
    other_user = await create_user()

    await add_to_cart(owner, "D0001", 1, False, db, now=TEST_NOW)

    owner_cart = await view_cart(owner, db, now=TEST_NOW)
    other_cart = await view_cart(other_user, db, now=TEST_NOW)

    assert [item.dish_id for item in owner_cart.items] == ["D0001"]
    assert other_cart.items == []
    assert other_cart.cart_id is None


@pytest.mark.anyio
async def test_view_cart_reports_items_that_are_no_longer_safe(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user()
    await add_to_cart(user, "D0010", 2, False, db, now=TEST_NOW)

    profile = await db.scalar(select(Profile).where(Profile.user_id == user.id))
    assert profile is not None
    profile.allergens = ["peanut"]
    await db.commit()

    cart = await view_cart(user, db, now=TEST_NOW)

    assert cart.items[0].warnings == ["allergen: contains peanut"]
    assert any("allergen: contains peanut" in warning for warning in cart.warnings)


@pytest.mark.anyio
async def test_view_cart_warns_when_restaurant_is_closed_and_hides_description(
    cart_context,
) -> None:
    db, create_user = cart_context
    user = await create_user()
    cart_id = uuid4()
    db.add(
        Cart(
            id=cart_id,
            user_id=user.id,
            restaurant_id="R013",
            version=1,
            is_active=True,
        )
    )
    db.add(CartItem(cart_id=cart_id, dish_id="D0301", quantity=1))
    await db.commit()

    cart = await view_cart(user, db, now=TEST_NOW)

    assert any("restaurant: marked closed" in warning for warning in cart.warnings)
    assert "description" not in cart.model_dump()
    assert "description" not in cart.items[0].model_dump()


@pytest.mark.anyio
async def test_cart_refuses_restaurant_outside_profile_city(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user(city="Bengaluru")

    with pytest.raises(ValueError, match="outside the profile city"):
        await add_to_cart(user, "D0027", 1, False, db, now=TEST_NOW)

    assert (await view_cart(user, db, now=TEST_NOW)).items == []


@pytest.mark.anyio
async def test_view_cart_calculates_total_and_longest_prep_time(cart_context) -> None:
    db, create_user = cart_context
    user = await create_user()

    await add_to_cart(user, "D0001", 3, False, db, now=TEST_NOW)
    cart = await add_to_cart(user, "D0003", 1, False, db, now=TEST_NOW)
    dishes = (
        await db.scalars(select(Dish).where(Dish.id.in_(["D0001", "D0003"])))
    ).all()

    assert cart.total == sum(
        dish.price * (3 if dish.id == "D0001" else 1) for dish in dishes
    )
    assert cart.eta_minutes == max(dish.prep_minutes for dish in dishes)
