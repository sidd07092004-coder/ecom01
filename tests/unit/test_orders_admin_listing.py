from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import (
    AttributeMaster,
    AttributeMasterValue,
    Category,
    Item,
    Order,
    ProductAttributeValue,
    User,
)


@pytest_asyncio.fixture
async def orders_listing_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield session_factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_actors_and_catalog(session_factory):
    async with session_factory() as db:
        admin = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Admin",
            Phone_Number=None,
            is_admin=True,
        )
        cust_a = User(
            email="customera@example.com",
            hashed_password=hash_password("pass-a"),
            Name="Customer A",
            Phone_Number="9001110001",
            is_admin=False,
        )
        cust_b = User(
            email="customerb@example.com",
            hashed_password=hash_password("pass-b"),
            Name="Customer B",
            Phone_Number="9001110002",
            is_admin=False,
        )
        cat = Category(name="Wall Decor", slug="wall-decor")
        db.add_all([admin, cust_a, cust_b, cat])
        await db.flush()

        item_vase = Item(
            name="Brass Vase",
            description="Handcrafted brass vase",
            price=600.0,
            stock=10,
            category="Wall Decor",
            category_id=cat.id,
        )
        item_lamp = Item(
            name="Artisan Lamp",
            description="Decorative lamp",
            price=1200.0,
            stock=10,
            category="Wall Decor",
            category_id=cat.id,
        )
        attr_finish = AttributeMaster(attribute_name="Finish", type="DROPDOWN", is_active=True)
        db.add_all([item_vase, item_lamp, attr_finish])
        await db.flush()

        val_antique = AttributeMasterValue(
            attribute_master_id=attr_finish.id,
            value="Antique",
            is_active=True,
        )
        db.add(val_antique)
        await db.flush()

        db.add(
            ProductAttributeValue(
                product_id=item_vase.id,
                attribute_master_id=attr_finish.id,
                value_id=val_antique.id,
            )
        )
        await db.commit()
        await db.refresh(admin)
        await db.refresh(cust_a)
        await db.refresh(cust_b)
        await db.refresh(item_vase)
        await db.refresh(item_lamp)
        await db.refresh(attr_finish)
        await db.refresh(val_antique)

    return {
        "admin": admin,
        "cust_a": cust_a,
        "cust_b": cust_b,
        "item_vase": item_vase,
        "item_lamp": item_lamp,
        "attr_finish": attr_finish,
        "val_antique": val_antique,
        "admin_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'admin@example.com', 'is_admin': True})}"
        },
        "cust_a_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'customera@example.com', 'is_admin': False})}"
        },
        "cust_b_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'customerb@example.com', 'is_admin': False})}"
        },
    }


@pytest.mark.asyncio
async def test_get_orders_all_returns_all_customers_orders_sorted_and_preserves_customer_isolation(
    orders_listing_env,
):
    session_factory = orders_listing_env
    ctx = await _seed_actors_and_catalog(session_factory)
    admin_headers = ctx["admin_headers"]
    cust_a_headers = ctx["cust_a_headers"]
    cust_b_headers = ctx["cust_b_headers"]
    cust_a = ctx["cust_a"]
    cust_b = ctx["cust_b"]
    item_vase = ctx["item_vase"]
    item_lamp = ctx["item_lamp"]
    attr_finish = ctx["attr_finish"]
    val_antique = ctx["val_antique"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 8. Empty database -> GET /orders/all returns HTTP 200 with []
        empty_resp = await client.get("/orders/all", headers=admin_headers)
        assert empty_resp.status_code == 200
        assert empty_resp.json() == []

        # 1. Customer A places first order (with selected attributes snapshot)
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": item_vase.id,
                    "quantity": 2,
                    "selected_attributes": [
                        {"attribute_id": attr_finish.id, "value_id": val_antique.id}
                    ],
                },
                headers=cust_a_headers,
            )
        ).status_code == 201
        order_a_resp = await client.post("/orders/", headers=cust_a_headers)
        assert order_a_resp.status_code == 201
        order_a = order_a_resp.json()

        # 2. Customer B places second order (newest)
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item_lamp.id, "quantity": 1},
                headers=cust_b_headers,
            )
        ).status_code == 201
        order_b_resp = await client.post("/orders/", headers=cust_b_headers)
        assert order_b_resp.status_code == 201
        order_b = order_b_resp.json()

        # Customer A places a third order sharing same timestamp as order_b to verify id DESC tie-break
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item_vase.id, "quantity": 1},
                headers=cust_a_headers,
            )
        ).status_code == 201
        order_a2_resp = await client.post("/orders/", headers=cust_a_headers)
        assert order_a2_resp.status_code == 201
        order_a2 = order_a2_resp.json()

        # Assign explicit deterministic timestamps: order_a oldest, order_b & order_a2 newer with identical timestamp
        t_old = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
        t_new = t_old + timedelta(hours=2)
        async with session_factory() as db:
            await db.execute(
                update(Order).where(Order.id == order_a["id"]).values(created_at=t_old)
            )
            await db.execute(
                update(Order)
                .where(Order.id.in_([order_b["id"], order_a2["id"]]))
                .values(created_at=t_new)
            )
            await db.commit()

        # 3-7. Admin has 0 personal orders; GET /orders/all returns all 3 customer orders newest-first
        all_resp = await client.get("/orders/all", headers=admin_headers)
        assert all_resp.status_code == 200
        all_orders = all_resp.json()
        assert [o["id"] for o in all_orders] == [order_a2["id"], order_b["id"], order_a["id"]]

        by_id = {o["id"]: o for o in all_orders}
        assert by_id[order_a["id"]]["user_id"] == cust_a.id
        assert by_id[order_a["id"]]["total_price"] == 1200.0
        assert len(by_id[order_a["id"]]["items"]) == 1
        assert by_id[order_a["id"]]["items"][0]["item_id"] == item_vase.id
        assert by_id[order_a["id"]]["items"][0]["product_id"] == item_vase.id
        assert by_id[order_a["id"]]["items"][0]["quantity"] == 2
        assert by_id[order_a["id"]]["items"][0]["selected_attributes"][0]["value"] == "Antique"

        assert by_id[order_b["id"]]["user_id"] == cust_b.id
        assert by_id[order_b["id"]]["total_price"] == 1200.0
        assert len(by_id[order_b["id"]]["items"]) == 1
        assert by_id[order_b["id"]]["items"][0]["item_id"] == item_lamp.id
        assert by_id[order_b["id"]]["items"][0]["product_id"] == item_lamp.id
        assert by_id[order_b["id"]]["items"][0]["selected_attributes"] == []

        assert by_id[order_a2["id"]]["user_id"] == cust_a.id

        # 9. Regular authenticated customers cannot access /orders/all
        assert (await client.get("/orders/all", headers=cust_a_headers)).status_code == 403
        assert (await client.get("/orders/all", headers=cust_b_headers)).status_code == 403

        # 10. Unauthenticated requests rejected (401 on invalid token; 401/403 when missing header)
        assert (
            await client.get("/orders/all", headers={"Authorization": "Bearer bad.token"})
        ).status_code == 401
        assert (await client.get("/orders/all")).status_code in (401, 403)

        # 11. GET /orders/ continues returning ONLY authenticated customer's own orders
        my_a = await client.get("/orders/", headers=cust_a_headers)
        assert my_a.status_code == 200
        assert [o["id"] for o in my_a.json()] == [order_a2["id"], order_a["id"]]
        assert all(o["user_id"] == cust_a.id for o in my_a.json())

        my_b = await client.get("/orders/", headers=cust_b_headers)
        assert my_b.status_code == 200
        assert [o["id"] for o in my_b.json()] == [order_b["id"]]

        # Admin has placed no orders -> GET /orders/ returns [] while /orders/all returned 3
        my_admin = await client.get("/orders/", headers=admin_headers)
        assert my_admin.status_code == 200
        assert my_admin.json() == []

        # 12. GET /orders/{order_id} blocks cross-customer access while allowing owner access
        assert (
            await client.get(f"/orders/{order_b['id']}", headers=cust_a_headers)
        ).status_code == 404
        assert (
            await client.get(f"/orders/{order_a['id']}", headers=cust_b_headers)
        ).status_code == 404
        assert (
            await client.get(f"/orders/{order_b['id']}", headers=cust_b_headers)
        ).status_code == 200

        # Check GET /admin/orders/search also searches across all customers without admin user_id filter
        search_b = await client.get("/admin/orders/search?q=customerb", headers=admin_headers)
        assert search_b.status_code == 200
        assert [o["id"] for o in search_b.json()] == [order_b["id"]]

        search_all = await client.get("/admin/orders/search", headers=admin_headers)
        assert search_all.status_code == 200
        assert {o["id"] for o in search_all.json()} == {
            order_a["id"],
            order_b["id"],
            order_a2["id"],
        }


@pytest.mark.asyncio
async def test_order_item_product_id_and_attribute_snapshot_end_to_end(orders_listing_env):
    """
    End-to-end verification of product creation -> DROPDOWN & TEXTBOX attribute configuration ->
    cart variants -> checkout snapshot copy -> POST/GET/all order responses -> historical immutability.
    """
    from src.models import OrderItem

    session_factory = orders_listing_env
    ctx = await _seed_actors_and_catalog(session_factory)
    admin_headers = ctx["admin_headers"]
    cust_a_headers = ctx["cust_a_headers"]
    cust_b_headers = ctx["cust_b_headers"]
    cust_a = ctx["cust_a"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        cat_resp = await client.post(
            "/admin/categories",
            json={"name": "Candles & Fragrance"},
            headers=admin_headers,
        )
        assert cat_resp.status_code == 201
        cat_id = cat_resp.json()["id"]

        # 1. Create product + secondary no-attribute product
        candle = (
            await client.post(
                "/items/",
                json={
                    "name": "Custom Gift Candle",
                    "description": "Soy wax candle",
                    "price": 750.0,
                    "stock": 10,
                    "category_id": cat_id,
                },
                headers=admin_headers,
            )
        ).json()
        plain_mug = (
            await client.post(
                "/items/",
                json={
                    "name": "Plain Ceramic Mug",
                    "description": "Unattributed mug",
                    "price": 350.0,
                    "stock": 10,
                    "category_id": cat_id,
                },
                headers=admin_headers,
            )
        ).json()

        # 2-6. Configure Color (Red, Black) DROPDOWN + Personalized Message TEXTBOX and map to candle
        attr_color = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Color", "type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).json()
        val_red = (
            await client.post(
                f"/admin/attributes/{attr_color['id']}/values",
                json={"value": "Red"},
                headers=admin_headers,
            )
        ).json()
        val_black = (
            await client.post(
                f"/admin/attributes/{attr_color['id']}/values",
                json={"value": "Black"},
                headers=admin_headers,
            )
        ).json()
        attr_msg = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Personalized Message", "type": "TEXTBOX"},
                headers=admin_headers,
            )
        ).json()

        map_ids = []
        for payload in (
            {"attribute_master_id": attr_color["id"], "value_id": val_red["id"]},
            {"attribute_master_id": attr_color["id"], "value_id": val_black["id"]},
            {"attribute_master_id": attr_msg["id"], "value_id": None},
        ):
            m = await client.post(
                f"/admin/products/{candle['id']}/attributes",
                json=payload,
                headers=admin_headers,
            )
            assert m.status_code == 201
            map_ids.append(m.json()["id"])

        # 7. Add cart line 1 (Color=Red + Message="Happy Birthday"), cart line 2 (Color=Black), cart line 3 (plain_mug)
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": candle["id"],
                    "quantity": 1,
                    "selected_attributes": [
                        {"attribute_id": attr_color["id"], "value_id": val_red["id"]},
                        {"attribute_id": attr_msg["id"], "text_value": "Happy Birthday"},
                    ],
                },
                headers=cust_a_headers,
            )
        ).status_code == 201
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": candle["id"],
                    "quantity": 2,
                    "selected_attributes": [
                        {"attribute_id": attr_color["id"], "value_id": val_black["id"]},
                    ],
                },
                headers=cust_a_headers,
            )
        ).status_code == 201
        assert (
            await client.post(
                "/cart/",
                json={"item_id": plain_mug["id"], "quantity": 1},
                headers=cust_a_headers,
            )
        ).status_code == 201

        # 8. Place order -> verify POST /orders/ includes product_id == item_id and snapshots
        placed_resp = await client.post("/orders/", headers=cust_a_headers)
        assert placed_resp.status_code == 201
        placed = placed_resp.json()
        order_id = placed["id"]
        assert len(placed["items"]) == 3
        for oi in placed["items"]:
            assert oi["product_id"] == oi["item_id"]

        # 15. Seed an older historical order item row without attribute selection
        async with session_factory() as db:
            legacy_order = Order(user_id=cust_a.id, status="Delivered", total_price=350.0)
            db.add(legacy_order)
            await db.flush()
            legacy_oi = OrderItem(
                order_id=legacy_order.id,
                item_id=plain_mug["id"],
                item_name=plain_mug["name"],
                quantity=1,
                price_at_time_of_purchase=350.0,
                selected_attributes=[],
            )
            db.add(legacy_oi)
            await db.commit()
            legacy_order_id = legacy_order.id

        # 16. Mutate, deactivate, delete mappings, and hard-delete source attribute AFTER checkout
        assert (
            await client.patch(
                f"/admin/attributes/{attr_color['id']}",
                json={"attribute_name": "Wax Color", "is_active": False},
                headers=admin_headers,
            )
        ).status_code == 200
        assert (
            await client.patch(
                f"/admin/attribute-values/{val_red['id']}",
                json={"value": "Crimson", "is_active": False},
                headers=admin_headers,
            )
        ).status_code == 200
        for mid in map_ids:
            assert (
                await client.delete(
                    f"/admin/product-attribute-values/{mid}", headers=admin_headers
                )
            ).status_code == 204
        assert (
            await client.delete(
                f"/admin/attributes/{attr_msg['id']}", headers=admin_headers
            )
        ).status_code == 204
        assert (
            await client.delete(
                f"/admin/attributes/{attr_color['id']}", headers=admin_headers
            )
        ).status_code == 204

        expected_red_birthday = [
            {
                "attribute_id": attr_color["id"],
                "attribute_name": "Color",
                "type": "DROPDOWN",
                "value_id": val_red["id"],
                "value": "Red",
            },
            {
                "attribute_id": attr_msg["id"],
                "attribute_name": "Personalized Message",
                "type": "TEXTBOX",
                "text_value": "Happy Birthday",
            },
        ]
        expected_black = [
            {
                "attribute_id": attr_color["id"],
                "attribute_name": "Color",
                "type": "DROPDOWN",
                "value_id": val_black["id"],
                "value": "Black",
            }
        ]

        # 9-14. Verify GET /orders/{order_id}, GET /orders/, GET /orders/all, GET /admin/orders/search
        for endpoint, headers in (
            (f"/orders/{order_id}", cust_a_headers),
            ("/orders/", cust_a_headers),
            ("/orders/all", admin_headers),
            ("/admin/orders/search", admin_headers),
        ):
            r = await client.get(endpoint, headers=headers)
            assert r.status_code == 200
            payload = r.json()
            order_obj = payload if isinstance(payload, dict) else next(o for o in payload if o["id"] == order_id)
            items = order_obj["items"]
            assert len(items) == 3
            for oi in items:
                assert oi["product_id"] == oi["item_id"]

            line_red = next(i for i in items if i["item_id"] == candle["id"] and i["quantity"] == 1)
            line_black = next(i for i in items if i["item_id"] == candle["id"] and i["quantity"] == 2)
            line_mug = next(i for i in items if i["item_id"] == plain_mug["id"])
            assert line_red["product_id"] == candle["id"]
            assert line_red["selected_attributes"] == expected_red_birthday
            assert line_black["product_id"] == candle["id"]
            assert line_black["selected_attributes"] == expected_black
            assert line_mug["product_id"] == plain_mug["id"]
            assert line_mug["selected_attributes"] == []

        # Legacy no-selection order returns selected_attributes=[] and product_id == item_id
        hist_legacy = await client.get(f"/orders/{legacy_order_id}", headers=cust_a_headers)
        assert hist_legacy.status_code == 200
        assert hist_legacy.json()["items"][0]["item_id"] == plain_mug["id"]
        assert hist_legacy.json()["items"][0]["product_id"] == plain_mug["id"]
        assert hist_legacy.json()["items"][0]["selected_attributes"] == []

        # 17. Customer B cannot read Customer A's order -> 404
        assert (await client.get(f"/orders/{order_id}", headers=cust_b_headers)).status_code == 404


def test_order_item_out_openapi_schema_includes_product_id_and_selected_attributes():
    app.openapi_schema = None
    schema = app.openapi()
    order_item_schema = schema["components"]["schemas"]["OrderItemOut"]
    props = order_item_schema["properties"]
    assert "item_id" in props
    assert "product_id" in props
    assert "selected_attributes" in props
    assert props["product_id"]["type"] == "integer"
    assert {"item_id", "product_id"}.issubset(set(order_item_schema.get("required", [])))
