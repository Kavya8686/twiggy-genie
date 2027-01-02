from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.policy import Profile as SafetyProfile
from app.core.policy import (
    get_block_reason,
    restaurant_block_reason,
)
from app.core.search import city_exists
from app.db.models import Cart, CartItem, Dish, Profile, Restaurant, User

MAX_CART_QUANTITY = 20


class CartItemView(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    subtotal: int
    warnings: list[str]


class CartView(BaseModel):
    cart_id: UUID | None
    version: int
    restaurant_id: str | None
    items: list[CartItemView]
    total: int
    eta_minutes: int
    warnings: list[str]


def _effective_now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


async def _active_cart(user: User, db: AsyncSession) -> Cart | None:
    return await db.scalar(
        select(Cart)
        .where(Cart.user_id == user.id, Cart.is_active.is_(True))
        .with_for_update()
    )


async def _safety_profile(user: User, db: AsyncSession) -> SafetyProfile:
    stored_profile = await db.scalar(
        select(Profile).where(Profile.user_id == user.id)
    )
    if (
        stored_profile is None
        or stored_profile.diet is None
        or stored_profile.city is None
    ):
        raise ValueError("A complete diet and city profile is required")

    try:
        return SafetyProfile(
            diet=stored_profile.diet,
            allergens=stored_profile.allergens or [],
            city=stored_profile.city,
            lat=stored_profile.lat,
            lng=stored_profile.lng,
            budget=stored_profile.budget or 0,
        )
    except ValidationError as error:
        raise ValueError("The user profile is invalid") from error


async def _dish_and_restaurant(
    dish_id: str,
    db: AsyncSession,
) -> Mapping[str, object] | None:
    statement = (
        select(
            Dish.id.label("dish_id"),
            Dish.name.label("dish_name"),
            Dish.price.label("price"),
            Dish.veg_type.label("veg_type"),
            Dish.jain_friendly.label("jain_friendly"),
            Dish.allergens.label("allergens"),
            Dish.prep_minutes.label("prep_minutes"),
            Restaurant.id.label("restaurant_id"),
            Restaurant.name.label("restaurant_name"),
            Restaurant.city.label("restaurant_city"),
            Restaurant.lat.label("restaurant_lat"),
            Restaurant.lng.label("restaurant_lng"),
            Restaurant.is_open.label("restaurant_is_open"),
            Restaurant.open_time.label("restaurant_open_time"),
            Restaurant.close_time.label("restaurant_close_time"),
        )
        .select_from(Dish)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(Dish.id == dish_id)
    )
    return (await db.execute(statement)).mappings().one_or_none()


def _dish_policy_fields(dish: Mapping[str, object]) -> dict[str, object]:
    return {
        "veg_type": dish["veg_type"],
        "jain_friendly": dish["jain_friendly"],
        "allergens": dish["allergens"],
    }


def _restaurant_policy_fields(dish: Mapping[str, object]) -> dict[str, object]:
    return {
        "is_open": dish["restaurant_is_open"],
        "open_time": dish["restaurant_open_time"],
        "close_time": dish["restaurant_close_time"],
    }


async def _validate_for_add(
    dish: Mapping[str, object],
    profile: SafetyProfile,
    db: AsyncSession,
    now: datetime,
) -> None:
    if not await city_exists(profile.city, db):
        raise ValueError(f"Unknown city: {profile.city}")
    if str(dish["restaurant_city"]).strip().casefold() != profile.city.strip().casefold():
        raise ValueError("The dish's restaurant is outside the profile city")

    reason = restaurant_block_reason(
        _restaurant_policy_fields(dish),
        now,
        enforce_hours=settings.enforce_hours,
    )
    if reason is not None:
        raise ValueError(reason)

    reason = get_block_reason(_dish_policy_fields(dish), profile)
    if reason is not None:
        raise ValueError(reason)


def _owned_cart_ids(user: User, cart: Cart):
    return select(Cart.id).where(
        Cart.id == cart.id,
        Cart.user_id == user.id,
        Cart.is_active.is_(True),
    )


async def _owned_item(
    user: User,
    cart: Cart,
    dish_id: str,
    db: AsyncSession,
) -> CartItem | None:
    return await db.scalar(
        select(CartItem)
        .join(Cart, Cart.id == CartItem.cart_id)
        .where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish_id,
            Cart.user_id == user.id,
            Cart.is_active.is_(True),
        )
    )


async def _bump_cart(
    user: User,
    cart: Cart,
    db: AsyncSession,
    restaurant_id: str | None,
) -> None:
    result = await db.execute(
        update(Cart)
        .where(
            Cart.id == cart.id,
            Cart.user_id == user.id,
            Cart.is_active.is_(True),
        )
        .values(
            version=Cart.version + 1,
            restaurant_id=restaurant_id,
        )
    )
    if result.rowcount != 1:
        raise ValueError("The active cart no longer exists")


async def add_to_cart(
    user: User,
    dish_id: str,
    quantity: int,
    replace_cart: bool,
    db: AsyncSession,
    *,
    now: datetime | None = None,
) -> CartView:
    if quantity < 0:
        raise ValueError("Quantity cannot be negative")
    if quantity > MAX_CART_QUANTITY:
        raise ValueError(f"Quantity cannot exceed {MAX_CART_QUANTITY}")

    cart = await _active_cart(user, db)
    if quantity == 0:
        if cart is None:
            return await view_cart(user, db, now=now)
        item = await _owned_item(user, cart, dish_id, db)
        if item is None:
            return await view_cart(user, db, now=now)

        await db.execute(
            delete(CartItem).where(
                CartItem.cart_id.in_(_owned_cart_ids(user, cart)),
                CartItem.dish_id == dish_id,
            )
        )
        remaining_count = await db.scalar(
            select(func.count(CartItem.dish_id))
            .join(Cart, Cart.id == CartItem.cart_id)
            .where(
                CartItem.cart_id == cart.id,
                Cart.user_id == user.id,
                Cart.is_active.is_(True),
            )
        )
        restaurant_id = cart.restaurant_id if remaining_count else None
        await _bump_cart(user, cart, db, restaurant_id)
        await db.commit()
        return await view_cart(user, db, now=now)

    dish = await _dish_and_restaurant(dish_id, db)
    if dish is None:
        raise LookupError(f"Dish not found: {dish_id}")
    profile = await _safety_profile(user, db)
    await _validate_for_add(dish, profile, db, _effective_now(now))

    dish_restaurant_id = str(dish["restaurant_id"])
    if cart is None:
        cart = Cart(
            id=uuid4(),
            user_id=user.id,
            restaurant_id=dish_restaurant_id,
            version=0,
            is_active=True,
        )
        db.add(cart)
        await db.flush()
    elif (
        cart.restaurant_id is not None
        and cart.restaurant_id != dish_restaurant_id
    ):
        if not replace_cart:
            raise ValueError("The active cart already contains another restaurant")
        await db.execute(
            delete(CartItem).where(
                CartItem.cart_id.in_(_owned_cart_ids(user, cart))
            )
        )

    existing_item = await _owned_item(user, cart, dish_id, db)
    if existing_item is not None and existing_item.quantity == quantity:
        return await view_cart(user, db, now=now)

    if existing_item is None:
        db.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    else:
        await db.execute(
            update(CartItem)
            .where(
                CartItem.cart_id.in_(_owned_cart_ids(user, cart)),
                CartItem.dish_id == dish_id,
            )
            .values(quantity=quantity)
        )

    await _bump_cart(user, cart, db, dish_restaurant_id)
    await db.commit()
    return await view_cart(user, db, now=now)


async def view_cart(
    user: User,
    db: AsyncSession,
    *,
    now: datetime | None = None,
) -> CartView:
    cart = await db.scalar(
        select(Cart).where(Cart.user_id == user.id, Cart.is_active.is_(True))
    )
    if cart is None:
        return CartView(
            cart_id=None,
            version=0,
            restaurant_id=None,
            items=[],
            total=0,
            eta_minutes=0,
            warnings=[],
        )

    rows = (
        await db.execute(
            select(
                Cart.restaurant_id.label("cart_restaurant_id"),
                CartItem.quantity.label("quantity"),
                Dish.id.label("dish_id"),
                Dish.name.label("dish_name"),
                Dish.price.label("price"),
                Dish.veg_type.label("veg_type"),
                Dish.jain_friendly.label("jain_friendly"),
                Dish.allergens.label("allergens"),
                Dish.prep_minutes.label("prep_minutes"),
                Restaurant.id.label("restaurant_id"),
                Restaurant.name.label("restaurant_name"),
                Restaurant.city.label("restaurant_city"),
                Restaurant.is_open.label("restaurant_is_open"),
                Restaurant.open_time.label("restaurant_open_time"),
                Restaurant.close_time.label("restaurant_close_time"),
            )
            .select_from(CartItem)
            .join(Cart, Cart.id == CartItem.cart_id)
            .join(Dish, Dish.id == CartItem.dish_id)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(
                Cart.id == cart.id,
                Cart.user_id == user.id,
                Cart.is_active.is_(True),
            )
            .order_by(Dish.id)
        )
    ).mappings().all()
    if not rows:
        return CartView(
            cart_id=cart.id,
            version=cart.version,
            restaurant_id=cart.restaurant_id,
            items=[],
            total=0,
            eta_minutes=0,
            warnings=[],
        )

    try:
        profile = await _safety_profile(user, db)
    except ValueError:
        profile = None

    city_is_known = (
        await city_exists(profile.city, db)
        if profile is not None
        else False
    )
    current_time = _effective_now(now)
    items: list[CartItemView] = []
    warnings: list[str] = []

    for row in rows:
        item_warnings: list[str] = []
        if profile is None:
            item_warnings.append("User profile is incomplete; safety cannot be verified")
        else:
            try:
                reason = get_block_reason(_dish_policy_fields(row), profile)
            except ValueError as error:
                reason = f"allergen metadata is invalid: {error}"
            if reason is not None:
                item_warnings.append(reason)
            if not city_is_known:
                item_warnings.append(f"Unknown profile city: {profile.city}")
            elif (
                str(row["restaurant_city"]).strip().casefold()
                != profile.city.strip().casefold()
            ):
                item_warnings.append("Restaurant is outside the profile city")

        if row["restaurant_id"] != row["cart_restaurant_id"]:
            item_warnings.append("Dish belongs to a different restaurant than the cart")
        restaurant_reason = restaurant_block_reason(
            _restaurant_policy_fields(row),
            current_time,
            enforce_hours=settings.enforce_hours,
        )
        if restaurant_reason is not None:
            item_warnings.append(restaurant_reason)

        item = CartItemView(
            dish_id=row["dish_id"],
            dish_name=row["dish_name"],
            quantity=row["quantity"],
            unit_price=row["price"],
            subtotal=row["price"] * row["quantity"],
            warnings=item_warnings,
        )
        items.append(item)
        warnings.extend(
            f"{item.dish_name}: {warning}" for warning in item_warnings
        )

    return CartView(
        cart_id=cart.id,
        version=cart.version,
        restaurant_id=cart.restaurant_id,
        items=items,
        total=sum(item.subtotal for item in items),
        eta_minutes=max(row["prep_minutes"] for row in rows),
        warnings=warnings,
    )
