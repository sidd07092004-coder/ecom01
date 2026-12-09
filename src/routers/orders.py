# src/routers/orders.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.orm import selectinload
from typing import List
from ..database import get_db
from ..models.order import Order, OrderItem
from ..models.cart import CartItem
from ..models.user import User
from ..schemas.order import OrderInDB
from ..dependencies import get_current_user, get_admin_user
from ..models.item import Item

router = APIRouter(prefix="/orders", tags=["Orders"])
""""
@router.post("/", response_model=OrderInDB, status_code=status.HTTP_201_CREATED)
async def place_order(
    current_user: User = Depends(get_current_user), 
    db: AsyncSession = Depends(get_db)
):
    """
    #Creates a new order from the user's current cart.
"""
    # Fetch all items from the user's cart
    cart_items_query = select(CartItem).where(CartItem.user_id == current_user.id)
    result = await db.execute(cart_items_query)
    cart_items = result.scalars().all()
    
    if not cart_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cart is empty, cannot place an order"
        )

    # Pre-order stock check
    for cart_item in cart_items:
        item_query = select(Item).where(Item.id == cart_item.item_id)
        result = await db.execute(item_query)
        db_item = result.scalars().first()
        
        if not db_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Item with ID {cart_item.item_id} not found"
            )
        
        if db_item.stock < cart_item.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for item '{db_item.name}'. Available: {db_item.stock}"
            )

    total_price = 0.0
    order_items_to_add = []
    
    # Create the order and its items in a single transaction
    new_order = Order(user_id=current_user.id)
    db.add(new_order)
    await db.flush()

    for cart_item in cart_items:
        item_query = select(Item).where(Item.id == cart_item.item_id)
        result = await db.execute(item_query)
        db_item = result.scalars().first()

        # Decrement the stock of the ordered item
        db_item.stock -= cart_item.quantity
        
        item_total = db_item.price * cart_item.quantity
        total_price += item_total
        
        new_order_item = OrderItem(
            order_id=new_order.id,
            item_id=cart_item.item_id,
            quantity=cart_item.quantity,
            price_at_time_of_purchase=db_item.price
        )
        order_items_to_add.append(new_order_item)

    db.add_all(order_items_to_add)
    new_order.total_price = total_price
    
    # Empty the user's cart
    delete_cart_query = delete(CartItem).where(CartItem.user_id == current_user.id)
    await db.execute(delete_cart_query)

    await db.commit()
    
    # After commit, the session is cleared. We need to query the new order with its items.
    query = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == new_order.id)
    )
    result = await db.execute(query)
    placed_order = result.scalars().first()

    if not placed_order:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve placed order"
        )
    
    return placed_order
"""

# src/routers/orders.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload , joinedload
from typing import List, Dict
from ..database import get_db
from ..models.order import Order, OrderItem
from ..models.item import Item
from ..models.cart import CartItem
from ..models.user import User
from ..schemas.order import OrderInDB
from ..dependencies import get_current_user
from ..services.locking import lock_user_for_update

router = APIRouter(prefix="/orders", tags=["Orders"])

@router.post("/", response_model=OrderInDB, status_code=status.HTTP_201_CREATED)
async def place_order(
    current_user: User = Depends(get_current_user), 
    db: AsyncSession = Depends(get_db)
):
    """
    Creates a new order from the user's current cart atomically.
    Acquires a per-user FOR UPDATE lock before reading cart items and locks affected
    Item rows in ascending Item ID order using FOR UPDATE before validating stock.
    """
    try:
        await lock_user_for_update(db, current_user.id)

        # Fetch all items from the user's cart after acquiring user lock
        cart_items_query = (
            select(CartItem)
            .where(CartItem.user_id == current_user.id)
            .order_by(CartItem.id.asc())
        )
        result = await db.execute(cart_items_query)
        cart_items = [
            item for item in result.scalars().all() if item.item_id is not None
        ]

        if not cart_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cart is empty, cannot place an order",
            )

        # Recalculate aggregate requested quantity per product across all cart lines
        requested_qty_by_item: Dict[int, int] = {}
        for cart_item in cart_items:
            requested_qty_by_item[cart_item.item_id] = (
                requested_qty_by_item.get(cart_item.item_id, 0) + cart_item.quantity
            )

        # Lock affected Item rows in ascending Item.id order to avoid deadlocks
        sorted_item_ids = sorted(requested_qty_by_item.keys())
        items_query = (
            select(Item)
            .where(Item.id.in_(sorted_item_ids))
            .order_by(Item.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await db.execute(items_query)
        db_items = result.scalars().all()
        db_items_map = {item.id: item for item in db_items}

        # Validate existence and sufficient stock only after acquiring locks
        for item_id in sorted_item_ids:
            db_item = db_items_map.get(item_id)
            if not db_item:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Item with ID {item_id} not found",
                )
            if db_item.stock < requested_qty_by_item[item_id]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Insufficient stock for item '{db_item.name}'. Available: {db_item.stock}",
                )

        total_price = 0.0
        order_items_to_add = []

        # Create the order, decrement stock, and create order items in the same transaction
        new_order = Order(user_id=current_user.id)
        db.add(new_order)
        await db.flush()

        for cart_item in cart_items:
            db_item = db_items_map[cart_item.item_id]
            db_item.stock -= cart_item.quantity

            item_total = db_item.price * cart_item.quantity
            total_price += item_total

            new_order_item = OrderItem(
                order_id=new_order.id,
                item_name=db_item.name,
                item_id=cart_item.item_id,
                quantity=cart_item.quantity,
                price_at_time_of_purchase=db_item.price,
                selected_attributes=[
                    dict(entry) for entry in (cart_item.selected_attributes or [])
                ],
            )
            order_items_to_add.append(new_order_item)

        db.add_all(order_items_to_add)
        new_order.total_price = total_price

        # Clear the user's cart only as part of the successful checkout transaction
        delete_cart_query = delete(CartItem).where(CartItem.user_id == current_user.id)
        await db.execute(delete_cart_query)

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to place order",
        ) from exc
    except Exception:
        await db.rollback()
        raise

    # Query the committed order with its items
    query = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == new_order.id)
    )
    result = await db.execute(query)
    placed_order = result.scalars().first()

    if not placed_order:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve placed order",
        )

    return placed_order

@router.get("/", response_model=List[OrderInDB])
async def get_my_orders(
    current_user: User = Depends(get_current_user), 
    db: AsyncSession = Depends(get_db)
):
    """
    Retrieves all past orders for the authenticated user, sorted newest-first.
    """
    query = (
        select(Order)
        .where(Order.user_id == current_user.id)
        .options(selectinload(Order.items))
        .order_by(Order.created_at.desc(), Order.id.desc())
    )
    result = await db.execute(query)
    orders = result.scalars().all()
    
    return orders


@router.get("/all", response_model=List[OrderInDB])
async def get_all_orders(
    current_user: User = Depends(get_admin_user), 
    db: AsyncSession = Depends(get_db)
):
    """
    Retrieves all customer orders executed till date, sorted newest-first (only for admin).
    """
    query = (
        select(Order)
        .options(selectinload(Order.items))
        .order_by(Order.created_at.desc(), Order.id.desc())
    )
    result = await db.execute(query)
    orders = result.scalars().all()
    
    return orders

@router.get("/{order_id}", response_model=OrderInDB)
async def get_order_by_id(
    order_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Retrieves a specific order by its ID for the authenticated user.
    """
    query = (
        select(Order)
        .options(selectinload(Order.items))
        .where(
            (Order.id == order_id) & (Order.user_id == current_user.id)
        )
    )
    result = await db.execute(query)
    order = result.scalars().first()

    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )
    
    return order
