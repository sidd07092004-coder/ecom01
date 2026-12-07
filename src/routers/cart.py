# src/routers/cart.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from typing import List
from ..database import get_db
from ..models.cart import CartItem
from ..models.item import Item
from ..models.user import User
from ..schemas.cart import CartItemCreate, CartItemUpdate, CartItemInDB
from ..dependencies import get_current_user
from ..services.attribute_service import (
    canonical_selection_key,
    resolve_item_category_fields,
    resolve_item_primary_image_url,
    validate_and_build_cart_selection_snapshot,
)
from ..services.locking import lock_user_for_update

router = APIRouter(prefix="/cart", tags=["Cart"])


def _cart_item_load_options() -> tuple:
    return (
        selectinload(CartItem.item).selectinload(Item.category_rel),
        selectinload(CartItem.item).selectinload(Item.images),
    )


async def _reload_cart_item(db: AsyncSession, cart_item_id: int) -> CartItem:
    return (
        await db.execute(
            select(CartItem)
            .where(CartItem.id == cart_item_id)
            .options(*_cart_item_load_options())
            .execution_options(populate_existing=True)
        )
    ).scalars().first()


def _build_cart_item_response(cart_item: CartItem) -> CartItemInDB:
    """Serialize a CartItem using its product's Category relationship and primary image URL."""
    if cart_item.item is None or cart_item.item_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Related product not found",
        )
    item = cart_item.item
    category_id, category_name, _ = resolve_item_category_fields(item)
    primary_url = resolve_item_primary_image_url(item)
    return CartItemInDB(
        id=cart_item.id,
        item_id=cart_item.item_id,
        quantity=cart_item.quantity,
        name=item.name,
        category_id=category_id,
        category=category_name,
        category_name=category_name,
        price=item.price,
        image=primary_url,
        primary_image_url=primary_url,
        selected_attributes=cart_item.selected_attributes or [],
    )


@router.get("/", response_model=List[CartItemInDB])
async def get_cart(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieves the current user's persistent cart.
    """
    query = (
        select(CartItem)
        .where(CartItem.user_id == current_user.id)
        .options(*_cart_item_load_options())
        .order_by(CartItem.id.asc())
    )
    result = await db.execute(query)
    cart_items = result.scalars().all()
    valid_cart_items = [
        item for item in cart_items
        if item.item is not None and item.item_id is not None
    ]
    return [_build_cart_item_response(item) for item in valid_cart_items]


@router.post("/", response_model=CartItemInDB, status_code=status.HTTP_201_CREATED)
async def add_item_to_cart(
    item: CartItemCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Adds a new item (with optional selected attributes) to the user's cart or merges quantity
    into an existing line with identical normalized attribute selections.
    Acquires a user-level row lock to serialize concurrent cart mutations and checkout.
    """
    if item.quantity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quantity must be greater than zero",
        )

    try:
        await lock_user_for_update(db, current_user.id)

        item_query = select(Item).where(Item.id == item.item_id)
        result = await db.execute(item_query)
        db_item = result.scalars().first()
        if not db_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found",
            )

        selected_snapshot = await validate_and_build_cart_selection_snapshot(
            db,
            product_id=item.item_id,
            selections=item.selected_attributes,
        )
        target_key = canonical_selection_key(selected_snapshot)

        cart_item_query = (
            select(CartItem)
            .where(
                (CartItem.user_id == current_user.id) & (CartItem.item_id == item.item_id)
            )
            .options(selectinload(CartItem.item))
            .order_by(CartItem.id.asc())
        )
        result = await db.execute(cart_item_query)
        existing_cart_items = result.scalars().all()

        current_total_quantity = sum(ci.quantity for ci in existing_cart_items)
        if current_total_quantity + item.quantity > db_item.stock:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{db_item.name}'. Only {db_item.stock} available.",
            )

        matching_cart_item = next(
            (
                ci
                for ci in existing_cart_items
                if canonical_selection_key(ci.selected_attributes) == target_key
            ),
            None,
        )

        if matching_cart_item is not None:
            matching_cart_item.quantity += item.quantity
            matching_cart_item.selected_attributes = selected_snapshot
            await db.commit()
            loaded_cart_item = await _reload_cart_item(db, matching_cart_item.id)
            return _build_cart_item_response(loaded_cart_item)

        new_cart_item = CartItem(
            user_id=current_user.id,
            item_id=item.item_id,
            quantity=item.quantity,
            selected_attributes=selected_snapshot,
        )
        db.add(new_cart_item)
        await db.commit()
        loaded_cart_item = await _reload_cart_item(db, new_cart_item.id)
        return _build_cart_item_response(loaded_cart_item)
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add item to cart",
        ) from exc
    except Exception:
        await db.rollback()
        raise


@router.put("/items/{cart_item_id}", response_model=CartItemInDB)
async def update_cart_line_by_id(
    cart_item_id: int,
    update_data: CartItemUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Updates the quantity of a specific cart line by its cart_item_id,
    enforcing aggregate product stock across all attribute variants in the cart.
    Acquires a user-level row lock to serialize concurrent cart mutations and checkout.
    """
    if update_data.quantity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quantity must be greater than zero",
        )

    try:
        await lock_user_for_update(db, current_user.id)

        cart_item = (
            await db.execute(
                select(CartItem)
                .where((CartItem.id == cart_item_id) & (CartItem.user_id == current_user.id))
                .options(selectinload(CartItem.item))
            )
        ).scalars().first()

        if not cart_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found in cart",
            )
        if cart_item.item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Related product not found",
            )

        sibling_lines = (
            await db.execute(
                select(CartItem).where(
                    (CartItem.user_id == current_user.id)
                    & (CartItem.item_id == cart_item.item_id)
                    & (CartItem.id != cart_item.id)
                )
            )
        ).scalars().all()
        other_lines_qty = sum(line.quantity for line in sibling_lines)

        if other_lines_qty + update_data.quantity > cart_item.item.stock:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{cart_item.item.name}'. Only {cart_item.item.stock} available.",
            )

        cart_item.quantity = update_data.quantity
        await db.commit()
        loaded_cart_item = await _reload_cart_item(db, cart_item.id)
        return _build_cart_item_response(loaded_cart_item)
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update cart item",
        ) from exc
    except Exception:
        await db.rollback()
        raise


@router.delete("/items/{cart_item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_cart_line_by_id(
    cart_item_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Removes one specific cart line by cart_item_id.
    Acquires a user-level row lock to serialize concurrent cart mutations and checkout.
    """
    try:
        await lock_user_for_update(db, current_user.id)

        result = await db.execute(
            delete(CartItem).where(
                (CartItem.id == cart_item_id) & (CartItem.user_id == current_user.id)
            )
        )
        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found in cart",
            )
        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to remove cart item",
        ) from exc
    except Exception:
        await db.rollback()
        raise


@router.put("/{item_id}", response_model=CartItemInDB)
async def update_cart_item(
    item_id: int,
    update_data: CartItemUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Updates the quantity of a specific item in the user's cart.
    Includes a check to ensure enough stock is available for the new quantity.
    Acquires a user-level row lock to serialize concurrent cart mutations and checkout.
    """
    if update_data.quantity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quantity must be greater than zero",
        )

    try:
        await lock_user_for_update(db, current_user.id)

        cart_item_query = (
            select(CartItem)
            .where(
                (CartItem.user_id == current_user.id) & (CartItem.item_id == item_id)
            )
            .options(selectinload(CartItem.item))
            .order_by(CartItem.id.asc())
        )
        result = await db.execute(cart_item_query)
        cart_items = result.scalars().all()

        if not cart_items:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found in cart",
            )

        if len(cart_items) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Multiple attribute variants exist for this item in cart. Use /cart/items/{cart_item_id} to update a specific cart line.",
            )

        cart_item = cart_items[0]

        if cart_item.item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Related product not found",
            )

        if update_data.quantity > cart_item.item.stock:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{cart_item.item.name}'. Only {cart_item.item.stock} available.",
            )

        cart_item.quantity = update_data.quantity
        await db.commit()
        loaded_cart_item = await _reload_cart_item(db, cart_item.id)
        return _build_cart_item_response(loaded_cart_item)
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update cart item",
        ) from exc
    except Exception:
        await db.rollback()
        raise


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_item_from_cart(
    item_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Removes all cart lines for a specific item_id from the user's cart.
    Acquires a user-level row lock to serialize concurrent cart mutations and checkout.
    """
    try:
        await lock_user_for_update(db, current_user.id)

        delete_query = delete(CartItem).where(
            (CartItem.user_id == current_user.id) & (CartItem.item_id == item_id)
        )
        result = await db.execute(delete_query)

        if result.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Item not found in cart",
            )

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to remove item from cart",
        ) from exc
    except Exception:
        await db.rollback()
        raise
