"""Comprehensive API and integration tests for Dynamic Product Attributes, Products, Cart, Orders, and OpenAPI."""

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import (
    AttributeMaster,
    AttributeMasterValue,
    CartItem,
    Category,
    Item,
    Order,
    OrderItem,
    ProductAttributeValue,
    User,
)


@pytest_asyncio.fixture
async def attr_test_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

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
        yield session_factory, engine
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_actors_and_products(session_factory):
    async with session_factory() as db:
        admin = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Admin User",
            Phone_Number=None,
            is_admin=True,
        )
        buyer = User(
            email="buyer@example.com",
            hashed_password=hash_password("buyerpass"),
            Name="Buyer User",
            Phone_Number="9876543210",
            is_admin=False,
        )
        category = Category(name="Candles", slug="candles")
        db.add_all([admin, buyer, category])
        await db.flush()

        prod_candle = Item(
            name="Decorative Candle",
            description="Handcrafted scented candle",
            price=500.0,
            stock=5,
            category="Candles",
            category_id=category.id,
            image="https://example.com/candle.jpg",
            is_featured=True,
        )
        prod_lamp = Item(
            name="Brass Lamp",
            description="Vintage brass lamp",
            price=1200.0,
            stock=4,
            category="Candles",
            category_id=category.id,
            image="https://example.com/lamp.jpg",
            is_featured=False,
        )
        db.add_all([prod_candle, prod_lamp])
        await db.commit()
        await db.refresh(category)
        await db.refresh(prod_candle)
        await db.refresh(prod_lamp)

    admin_token = create_access_token({"email": "admin@example.com", "is_admin": True})
    buyer_token = create_access_token({"email": "buyer@example.com", "is_admin": False})
    return {
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
        "buyer_headers": {"Authorization": f"Bearer {buyer_token}"},
        "category": category,
        "prod_candle": prod_candle,
        "prod_lamp": prod_lamp,
    }


@pytest.mark.asyncio
async def test_attribute_master_crud_validation_type_safety_and_cascade_delete(attr_test_env):
    session_factory, _ = attr_test_env
    ctx = await _seed_actors_and_products(session_factory)
    admin_headers = ctx["admin_headers"]
    buyer_headers = ctx["buyer_headers"]
    prod_candle = ctx["prod_candle"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Unauthorized & non-admin rejected across management endpoints
        assert (await client.post("/admin/attributes", json={"attribute_name": "Color", "type": "DROPDOWN"})).status_code in (401, 403)
        assert (await client.get("/admin/attributes", headers=buyer_headers)).status_code == 403
        assert (await client.post("/admin/attributes", json={"attribute_name": "Color", "type": "DROPDOWN"}, headers=buyer_headers)).status_code == 403
        assert (await client.patch("/admin/attributes/1", json={"is_active": False}, headers=buyer_headers)).status_code == 403
        assert (await client.delete("/admin/attributes/1", headers=buyer_headers)).status_code == 403

        # 2. Reject invalid types and blank names
        assert (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Color", "type": "MULTI_SELECT"},
                headers=admin_headers,
            )
        ).status_code == 422
        assert (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "   ", "type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).status_code == 422

        # 3. Create attributes with normalized names & default is_active = true
        r_color = await client.post(
            "/admin/attributes",
            json={"attribute_name": "  Primary   Color  ", "type": "DROPDOWN"},
            headers=admin_headers,
        )
        assert r_color.status_code == 201
        color = r_color.json()
        assert color["attribute_name"] == "Primary Color"
        assert color["type"] == "DROPDOWN"
        assert color["is_active"] is True

        r_msg = await client.post(
            "/admin/attributes",
            json={"attribute_name": "Personalized Message", "type": "TEXTBOX"},
            headers=admin_headers,
        )
        assert r_msg.status_code == 201
        msg = r_msg.json()
        assert msg["is_active"] is True

        r_size = await client.post(
            "/admin/attributes",
            json={"attribute_name": "Size", "type": "DISPLAY_ONLY"},
            headers=admin_headers,
        )
        assert r_size.status_code == 201
        size = r_size.json()

        # 4. Reject case-insensitive duplicate attribute names
        dup_resp = await client.post(
            "/admin/attributes",
            json={"attribute_name": "primary color", "type": "DROPDOWN"},
            headers=admin_headers,
        )
        assert dup_resp.status_code == 409

        # 5. Deactivate & reactivate without physical deletion + active filter
        deact = await client.patch(
            f"/admin/attributes/{color['id']}",
            json={"is_active": False},
            headers=admin_headers,
        )
        assert deact.status_code == 200
        assert deact.json()["is_active"] is False

        all_list = (await client.get("/admin/attributes", headers=admin_headers)).json()
        assert len(all_list) == 3
        active_list = (await client.get("/admin/attributes?is_active=true", headers=admin_headers)).json()
        inactive_list = (await client.get("/admin/attributes?is_active=false", headers=admin_headers)).json()
        assert {a["id"] for a in active_list} == {msg["id"], size["id"]}
        assert [a["id"] for a in inactive_list] == [color["id"]]

        react = await client.patch(
            f"/admin/attributes/{color['id']}",
            json={"is_active": True, "attribute_name": "Color"},
            headers=admin_headers,
        )
        assert react.status_code == 200
        assert react.json()["is_active"] is True
        assert react.json()["attribute_name"] == "Color"

        # 6. Prevent unsafe type changes when values or mappings exist
        val_red = (
            await client.post(
                f"/admin/attributes/{color['id']}/values",
                json={"value": "Red"},
                headers=admin_headers,
            )
        ).json()
        map_color = (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": color["id"], "value_id": val_red["id"]},
                headers=admin_headers,
            )
        ).json()
        assert (
            await client.patch(
                f"/admin/attributes/{color['id']}",
                json={"type": "TEXTBOX"},
                headers=admin_headers,
            )
        ).status_code == 400

        # TEXTBOX mapped to product cannot change to DROPDOWN
        map_msg = (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": msg["id"], "value_id": None},
                headers=admin_headers,
            )
        ).json()
        assert map_msg["value_id"] is None
        assert (
            await client.patch(
                f"/admin/attributes/{msg['id']}",
                json={"type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).status_code == 400

        # Attribute with NO values and NO mappings CAN safely change type
        r_tmp = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Temp Attr", "type": "TEXTBOX"},
                headers=admin_headers,
            )
        ).json()
        assert (
            await client.patch(
                f"/admin/attributes/{r_tmp['id']}",
                json={"type": "DISPLAY_ONLY"},
                headers=admin_headers,
            )
        ).status_code == 200

        # Retrieve attribute detail with values
        detail = await client.get(f"/admin/attributes/{color['id']}", headers=admin_headers)
        assert detail.status_code == 200
        assert [v["id"] for v in detail.json()["values"]] == [val_red["id"]]

        # 7. Hard delete attribute cascades values and product mappings
        del_resp = await client.delete(f"/admin/attributes/{color['id']}", headers=admin_headers)
        assert del_resp.status_code == 204
        assert (await client.get(f"/admin/attributes/{color['id']}", headers=admin_headers)).status_code == 404
        assert (await client.get(f"/admin/attribute-values/{val_red['id']}", headers=admin_headers)).status_code == 404

        remaining_mappings = (
            await client.get(f"/admin/products/{prod_candle.id}/attributes", headers=admin_headers)
        ).json()
        assert [m["id"] for m in remaining_mappings] == [map_msg["id"]]

    async with session_factory() as db:
        assert (
            await db.execute(
                select(func.count()).select_from(ProductAttributeValue).where(ProductAttributeValue.id == map_color["id"])
            )
        ).scalar_one() == 0


@pytest.mark.asyncio
async def test_attribute_values_and_product_mapping_crud_validations(attr_test_env):
    session_factory, _ = attr_test_env
    ctx = await _seed_actors_and_products(session_factory)
    admin_headers = ctx["admin_headers"]
    buyer_headers = ctx["buyer_headers"]
    prod_candle = ctx["prod_candle"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        color = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Color", "type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).json()
        fragrance = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Fragrance", "type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).json()
        msg = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Message", "type": "TEXTBOX"},
                headers=admin_headers,
            )
        ).json()
        inactive_attr = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Material", "type": "DISPLAY_ONLY", "is_active": False},
                headers=admin_headers,
            )
        ).json()

        # Non-admin rejected on value and mapping endpoints
        assert (
            await client.post(
                f"/admin/attributes/{color['id']}/values",
                json={"value": "Red"},
                headers=buyer_headers,
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": msg["id"], "value_id": None},
                headers=buyer_headers,
            )
        ).status_code == 403

        # Reject creating values on nonexistent attribute or TEXTBOX attribute
        assert (
            await client.post(
                "/admin/attributes/999999/values",
                json={"value": "Ghost"},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/admin/attributes/{msg['id']}/values",
                json={"value": "Preset"},
                headers=admin_headers,
            )
        ).status_code == 400

        # Create values under Color
        v_red = (
            await client.post(
                f"/admin/attributes/{color['id']}/values",
                json={"value": "  Red  "},
                headers=admin_headers,
            )
        ).json()
        assert v_red["value"] == "Red"
        assert v_red["is_active"] is True

        v_black = (
            await client.post(
                f"/admin/attributes/{color['id']}/values",
                json={"value": "Black"},
                headers=admin_headers,
            )
        ).json()

        # Reject duplicate value under same attribute (case-insensitive)
        assert (
            await client.post(
                f"/admin/attributes/{color['id']}/values",
                json={"value": "red"},
                headers=admin_headers,
            )
        ).status_code == 409

        # Same value string allowed under a DIFFERENT attribute
        v_frag_red = (
            await client.post(
                f"/admin/attributes/{fragrance['id']}/values",
                json={"value": "Red"},
                headers=admin_headers,
            )
        )
        assert v_frag_red.status_code == 201
        v_rose = (
            await client.post(
                f"/admin/attributes/{fragrance['id']}/values",
                json={"value": "Rose"},
                headers=admin_headers,
            )
        ).json()

        # Deactivate and reactivate value independently while parent attribute stays active
        patch_val = await client.patch(
            f"/admin/attribute-values/{v_black['id']}",
            json={"is_active": False, "value": "Matte Black"},
            headers=admin_headers,
        )
        assert patch_val.status_code == 200
        assert patch_val.json()["is_active"] is False
        assert patch_val.json()["value"] == "Matte Black"

        all_color_vals = (
            await client.get(f"/admin/attributes/{color['id']}/values", headers=admin_headers)
        ).json()
        active_color_vals = (
            await client.get(f"/admin/attributes/{color['id']}/values?is_active=true", headers=admin_headers)
        ).json()
        assert len(all_color_vals) == 2
        assert [v["id"] for v in active_color_vals] == [v_red["id"]]

        # Reactivate value
        assert (
            await client.patch(
                f"/admin/attribute-values/{v_black['id']}",
                json={"is_active": True},
                headers=admin_headers,
            )
        ).json()["is_active"] is True

        # Mapping validations
        assert (
            await client.post(
                "/admin/products/999999/attributes",
                json={"attribute_master_id": color["id"], "value_id": v_red["id"]},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": 999999, "value_id": v_red["id"]},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": inactive_attr["id"], "value_id": 1},
                headers=admin_headers,
            )
        ).status_code == 400
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": color["id"], "value_id": 999999},
                headers=admin_headers,
            )
        ).status_code == 404
        # Value belonging to Fragrance rejected when mapping Color
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": color["id"], "value_id": v_rose["id"]},
                headers=admin_headers,
            )
        ).status_code == 400
        # DROPDOWN with null value_id rejected
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": color["id"], "value_id": None},
                headers=admin_headers,
            )
        ).status_code == 400
        # TEXTBOX with non-null value_id rejected
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": msg["id"], "value_id": v_red["id"]},
                headers=admin_headers,
            )
        ).status_code == 400

        # Valid mappings succeed and return full attribute + value details
        m1 = await client.post(
            f"/admin/products/{prod_candle.id}/attributes",
            json={"attribute_master_id": color["id"], "value_id": v_red["id"]},
            headers=admin_headers,
        )
        assert m1.status_code == 201
        m1_body = m1.json()
        assert m1_body["attribute_name"] == "Color"
        assert m1_body["value"] == "Red"
        assert m1_body["attribute"]["id"] == color["id"]
        assert m1_body["attribute_value"]["id"] == v_red["id"]

        m2 = await client.post(
            f"/admin/products/{prod_candle.id}/attributes",
            json={"attribute_master_id": msg["id"], "value_id": None},
            headers=admin_headers,
        )
        assert m2.status_code == 201

        # Reject duplicate mappings (both DROPDOWN and TEXTBOX)
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": color["id"], "value_id": v_red["id"]},
                headers=admin_headers,
            )
        ).status_code == 409
        assert (
            await client.post(
                f"/admin/products/{prod_candle.id}/attributes",
                json={"attribute_master_id": msg["id"], "value_id": None},
                headers=admin_headers,
            )
        ).status_code == 409

        # PATCH mapping updates value cleanly and rejects cross-attribute value
        assert (
            await client.patch(
                f"/admin/product-attribute-values/{m1_body['id']}",
                json={"value_id": v_rose["id"]},
                headers=admin_headers,
            )
        ).status_code == 400
        upd_m1 = await client.patch(
            f"/admin/product-attribute-values/{m1_body['id']}",
            json={"value_id": v_black["id"]},
            headers=admin_headers,
        )
        assert upd_m1.status_code == 200
        assert upd_m1.json()["value_id"] == v_black["id"]
        assert upd_m1.json()["value"] == "Matte Black"

        # Hard delete value cascades mapping
        assert (
            await client.delete(
                f"/admin/attribute-values/{v_black['id']}",
                headers=admin_headers,
            )
        ).status_code == 204
        mappings_after_val_del = (
            await client.get(f"/admin/products/{prod_candle.id}/attributes", headers=admin_headers)
        ).json()
        assert [m["id"] for m in mappings_after_val_del] == [m2.json()["id"]]

        # Delete remaining mapping directly
        assert (
            await client.delete(
                f"/admin/product-attribute-values/{m2.json()['id']}",
                headers=admin_headers,
            )
        ).status_code == 204
        assert (
            await client.get(f"/admin/products/{prod_candle.id}/attributes", headers=admin_headers)
        ).json() == []


@pytest.mark.asyncio
async def test_public_and_admin_product_endpoints_and_no_n_plus_1(attr_test_env):
    session_factory, engine = attr_test_env
    ctx = await _seed_actors_and_products(session_factory)
    admin_headers = ctx["admin_headers"]
    category = ctx["category"]
    prod_candle = ctx["prod_candle"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        color = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Color", "type": "DROPDOWN"},
                headers=admin_headers,
            )
        ).json()
        size = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Size", "type": "DISPLAY_ONLY"},
                headers=admin_headers,
            )
        ).json()
        msg = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Personalized Message", "type": "TEXTBOX"},
                headers=admin_headers,
            )
        ).json()
        hidden_attr = (
            await client.post(
                "/admin/attributes",
                json={"attribute_name": "Internal Tag", "type": "DISPLAY_ONLY"},
                headers=admin_headers,
            )
        ).json()

        red = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Red"}, headers=admin_headers)).json()
        black = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Black"}, headers=admin_headers)).json()
        v12 = (await client.post(f"/admin/attributes/{size['id']}/values", json={"value": "12 Inches"}, headers=admin_headers)).json()
        v_tag = (await client.post(f"/admin/attributes/{hidden_attr['id']}/values", json={"value": "VIP"}, headers=admin_headers)).json()

        # Map all 4 attributes to Decorative Candle
        for payload in (
            {"attribute_master_id": color["id"], "value_id": red["id"]},
            {"attribute_master_id": color["id"], "value_id": black["id"]},
            {"attribute_master_id": size["id"], "value_id": v12["id"]},
            {"attribute_master_id": msg["id"], "value_id": None},
            {"attribute_master_id": hidden_attr["id"], "value_id": v_tag["id"]},
        ):
            assert (
                await client.post(
                    f"/admin/products/{prod_candle.id}/attributes",
                    json=payload,
                    headers=admin_headers,
                )
            ).status_code == 201

        # Deactivate 'Black' value and 'Internal Tag' attribute
        assert (await client.patch(f"/admin/attribute-values/{black['id']}", json={"is_active": False}, headers=admin_headers)).status_code == 200
        assert (await client.patch(f"/admin/attributes/{hidden_attr['id']}", json={"is_active": False}, headers=admin_headers)).status_code == 200

        expected_public_attrs = [
            {
                "attribute_id": color["id"],
                "attribute_name": "Color",
                "type": "DROPDOWN",
                "values": [{"value_id": red["id"], "value": "Red"}],
            },
            {
                "attribute_id": size["id"],
                "attribute_name": "Size",
                "type": "DISPLAY_ONLY",
                "values": [{"value_id": v12["id"], "value": "12 Inches"}],
            },
            {
                "attribute_id": msg["id"],
                "attribute_name": "Personalized Message",
                "type": "TEXTBOX",
                "values": [],
            },
        ]

        # Check all public product endpoints consistently return only active attributes & active values
        pub_detail = (await client.get(f"/public/products/{prod_candle.id}")).json()
        assert pub_detail["attributes"] == expected_public_attrs
        assert "stock" not in pub_detail

        pub_list = (await client.get("/public/products")).json()
        candle_pub = next(p for p in pub_list if p["id"] == prod_candle.id)
        assert candle_pub["attributes"] == expected_public_attrs

        pub_cat = (await client.get(f"/public/categories/{category.id}")).json()
        candle_in_cat = next(p for p in pub_cat["products"] if p["id"] == prod_candle.id)
        assert candle_in_cat["attributes"] == expected_public_attrs

        pub_cats = (await client.get("/public/categories")).json()
        candle_in_cats = next(p for c in pub_cats if c["id"] == category.id for p in c["products"] if p["id"] == prod_candle.id)
        assert candle_in_cats["attributes"] == expected_public_attrs

        # Legacy public item endpoints also include active attributes
        for url in (
            f"/items/{prod_candle.id}",
            "/items/products",
            "/items/homepage/latest",
            "/items/homepage/featured",
            "/items/products/search?q=Candle",
            "/items/products/Candles",
        ):
            resp = await client.get(url)
            assert resp.status_code == 200
            payload = resp.json()
            target = payload if isinstance(payload, dict) else next(p for p in payload if p["id"] == prod_candle.id)
            assert target["attributes"] == expected_public_attrs

        # Admin product endpoints expose both active attributes and full active/inactive mappings
        admin_stock = (await client.get("/items/admin_stock", headers=admin_headers)).json()
        admin_candle = next(p for p in admin_stock if p["id"] == prod_candle.id)
        assert admin_candle["stock"] == 5
        assert admin_candle["attributes"] == expected_public_attrs
        assert len(admin_candle["attribute_mappings"]) == 5
        inactive_mapping = next(m for m in admin_candle["attribute_mappings"] if m["value_id"] == black["id"])
        assert inactive_mapping["value_is_active"] is False

        admin_search = (await client.get("/admin/products/search?q=Candle", headers=admin_headers)).json()
        assert len(admin_search[0]["attribute_mappings"]) == 5

        # Reactivating 'Black' makes it visible in public API again without recreating mappings
        assert (await client.patch(f"/admin/attribute-values/{black['id']}", json={"is_active": True}, headers=admin_headers)).status_code == 200
        pub_after_react = (await client.get(f"/public/products/{prod_candle.id}")).json()
        color_entry = next(a for a in pub_after_react["attributes"] if a["attribute_id"] == color["id"])
        assert [v["value"] for v in color_entry["values"]] == ["Red", "Black"]

        # Verify no N+1 queries when listing multiple products with attributes
        query_count = 0

        def _count_queries(_conn, _cursor, _statement, _parameters, _context, _executemany):
            nonlocal query_count
            query_count += 1

        event.listen(engine.sync_engine, "before_cursor_execute", _count_queries)
        try:
            await client.get("/public/products")
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _count_queries)
        # Batched selectinload should use a small constant number of queries (Items + images + category + mappings + attrs + vals = <= 7)
        assert query_count <= 7


@pytest.mark.asyncio
async def test_cart_and_order_integration_merge_stock_validation_and_historical_snapshot(attr_test_env):
    session_factory, _ = attr_test_env
    ctx = await _seed_actors_and_products(session_factory)
    admin_headers = ctx["admin_headers"]
    buyer_headers = ctx["buyer_headers"]
    prod_candle = ctx["prod_candle"]  # stock = 5
    prod_lamp = ctx["prod_lamp"]  # stock = 4

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Setup attributes & values
        color = (await client.post("/admin/attributes", json={"attribute_name": "Color", "type": "DROPDOWN"}, headers=admin_headers)).json()
        size = (await client.post("/admin/attributes", json={"attribute_name": "Size", "type": "DISPLAY_ONLY"}, headers=admin_headers)).json()
        msg = (await client.post("/admin/attributes", json={"attribute_name": "Personalized Message", "type": "TEXTBOX"}, headers=admin_headers)).json()
        lamp_finish = (await client.post("/admin/attributes", json={"attribute_name": "Finish", "type": "DROPDOWN"}, headers=admin_headers)).json()

        red = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Red"}, headers=admin_headers)).json()
        black = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Black"}, headers=admin_headers)).json()
        blue_inactive = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Blue", "is_active": False}, headers=admin_headers)).json()
        v12 = (await client.post(f"/admin/attributes/{size['id']}/values", json={"value": "12 Inches"}, headers=admin_headers)).json()
        antique = (await client.post(f"/admin/attributes/{lamp_finish['id']}/values", json={"value": "Antique"}, headers=admin_headers)).json()

        # Map attributes to prod_candle and prod_lamp
        for pid, payload in (
            (prod_candle.id, {"attribute_master_id": color["id"], "value_id": red["id"]}),
            (prod_candle.id, {"attribute_master_id": color["id"], "value_id": black["id"]}),
            (prod_candle.id, {"attribute_master_id": color["id"], "value_id": blue_inactive["id"]}),
            (prod_candle.id, {"attribute_master_id": size["id"], "value_id": v12["id"]}),
            (prod_candle.id, {"attribute_master_id": msg["id"], "value_id": None}),
            (prod_lamp.id, {"attribute_master_id": lamp_finish["id"], "value_id": antique["id"]}),
        ):
            assert (await client.post(f"/admin/products/{pid}/attributes", json=payload, headers=admin_headers)).status_code == 201

        # 1. Reject invalid customer selections
        # DISPLAY_ONLY selection rejected
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": size["id"], "value_id": v12["id"]}],
                },
                headers=buyer_headers,
            )
        ).status_code == 400

        # Inactive value rejected
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": color["id"], "value_id": blue_inactive["id"]}],
                },
                headers=buyer_headers,
            )
        ).status_code == 400

        # Value mapped to DIFFERENT product rejected on candle
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": lamp_finish["id"], "value_id": antique["id"]}],
                },
                headers=buyer_headers,
            )
        ).status_code == 400

        # Blank TEXTBOX rejected
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": msg["id"], "text_value": "   "}],
                },
                headers=buyer_headers,
            )
        ).status_code == 422

        # Duplicate attribute_id in single payload rejected
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [
                        {"attribute_id": color["id"], "value_id": red["id"]},
                        {"attribute_id": color["id"], "value_id": black["id"]},
                    ],
                },
                headers=buyer_headers,
            )
        ).status_code == 400

        # 2. Backward compatibility: add lamp without selected_attributes
        lamp_cart = await client.post(
            "/cart/",
            json={"item_id": prod_lamp.id, "quantity": 1},
            headers=buyer_headers,
        )
        assert lamp_cart.status_code == 201
        assert lamp_cart.json()["selected_attributes"] == []

        # 3. Add candle with DROPDOWN + TEXTBOX
        c_line1 = await client.post(
            "/cart/",
            json={
                "item_id": prod_candle.id,
                "quantity": 1,
                "selected_attributes": [
                    {"attribute_id": color["id"], "value_id": black["id"]},
                    {"attribute_id": msg["id"], "text_value": "Happy Birthday"},
                ],
            },
            headers=buyer_headers,
        )
        assert c_line1.status_code == 201
        assert c_line1.json()["selected_attributes"] == [
            {
                "attribute_id": color["id"],
                "attribute_name": "Color",
                "type": "DROPDOWN",
                "value_id": black["id"],
                "value": "Black",
            },
            {
                "attribute_id": msg["id"],
                "attribute_name": "Personalized Message",
                "type": "TEXTBOX",
                "text_value": "Happy Birthday",
            },
        ]

        # 4. Same product + identical normalized selection (reversed order + whitespace) MERGES quantity
        c_line1_merged = await client.post(
            "/cart/",
            json={
                "item_id": prod_candle.id,
                "quantity": 2,
                "selected_attributes": [
                    {"attribute_id": msg["id"], "text_value": "  Happy Birthday  "},
                    {"attribute_id": color["id"], "value_id": black["id"]},
                ],
            },
            headers=buyer_headers,
        )
        assert c_line1_merged.status_code == 201
        assert c_line1_merged.json()["id"] == c_line1.json()["id"]
        assert c_line1_merged.json()["quantity"] == 3

        # 5. Same product + different attribute selection creates SEPARATE cart line
        c_line2 = await client.post(
            "/cart/",
            json={
                "item_id": prod_candle.id,
                "quantity": 2,
                "selected_attributes": [
                    {"attribute_id": color["id"], "value_id": red["id"]},
                ],
            },
            headers=buyer_headers,
        )
        assert c_line2.status_code == 201
        assert c_line2.json()["id"] != c_line1.json()["id"]

        # 6. Aggregate stock enforced across separate cart lines (candle stock=5, currently 3 + 2 = 5)
        over_stock = await client.post(
            "/cart/",
            json={
                "item_id": prod_candle.id,
                "quantity": 1,
                "selected_attributes": [
                    {"attribute_id": color["id"], "value_id": red["id"]},
                ],
            },
            headers=buyer_headers,
        )
        assert over_stock.status_code == 400
        assert "Insufficient stock" in over_stock.json()["detail"]

        # Line-specific PUT also enforces aggregate stock (3 + 3 = 6 > 5 rejected; 3 + 1 = 4 -> ok then restore)
        assert (
            await client.put(
                f"/cart/items/{c_line2.json()['id']}",
                json={"quantity": 3},
                headers=buyer_headers,
            )
        ).status_code == 400

        # Ensure customer TEXTBOX input was NOT inserted into attribute_master_values
        async with session_factory() as db:
            txt_values = (
                await db.execute(
                    select(AttributeMasterValue).where(
                        AttributeMasterValue.attribute_master_id == msg["id"]
                    )
                )
            ).scalars().all()
            assert txt_values == []

        # 7. Place order: snapshot copied to order_items, stock decremented by aggregate qty (5 - 5 = 0), cart cleared
        order_resp = await client.post("/orders/", headers=buyer_headers)
        assert order_resp.status_code == 201
        order_body = order_resp.json()
        assert order_body["total_price"] == 1200.0 + (500.0 * 5)
        assert len(order_body["items"]) == 3

        assert (await client.get("/cart/", headers=buyer_headers)).json() == []
        admin_candle = next(
            p for p in (await client.get("/items/admin_stock", headers=admin_headers)).json() if p["id"] == prod_candle.id
        )
        assert admin_candle["stock"] == 0

        # 8. Mutate, deactivate, AND hard-delete master attributes/values -> historical order snapshot preserved!
        assert (
            await client.patch(
                f"/admin/attributes/{color['id']}",
                json={"attribute_name": "Shade", "is_active": False},
                headers=admin_headers,
            )
        ).status_code == 200
        assert (
            await client.patch(
                f"/admin/attribute-values/{black['id']}",
                json={"value": "Charcoal", "is_active": False},
                headers=admin_headers,
            )
        ).status_code == 200
        assert (await client.delete(f"/admin/attributes/{msg['id']}", headers=admin_headers)).status_code == 204
        assert (await client.delete(f"/admin/attributes/{color['id']}", headers=admin_headers)).status_code == 204

        hist_order = await client.get(f"/orders/{order_body['id']}", headers=buyer_headers)
        assert hist_order.status_code == 200
        hist_items = hist_order.json()["items"]
        candle_line_3 = next(i for i in hist_items if i["item_id"] == prod_candle.id and i["quantity"] == 3)
        assert candle_line_3["product_id"] == candle_line_3["item_id"] == prod_candle.id
        assert candle_line_3["selected_attributes"] == [
            {
                "attribute_id": color["id"],
                "attribute_name": "Color",
                "type": "DROPDOWN",
                "value_id": black["id"],
                "value": "Black",
            },
            {
                "attribute_id": msg["id"],
                "attribute_name": "Personalized Message",
                "type": "TEXTBOX",
                "text_value": "Happy Birthday",
            },
        ]

        # Admin order search also returns historical selected_attributes
        admin_orders = (await client.get("/admin/orders/search?q=buyer@example.com", headers=admin_headers)).json()
        assert len(admin_orders) == 1
        assert any(
            i["selected_attributes"] == candle_line_3["selected_attributes"]
            for i in admin_orders[0]["items"]
        )


def test_openapi_schema_includes_all_attribute_endpoints_and_schemas():
    schema = app.openapi()
    paths = schema["paths"]
    expected_paths = {
        "/admin/attributes",
        "/admin/attributes/{attribute_id}",
        "/admin/attributes/{attribute_id}/values",
        "/admin/attribute-values/{value_id}",
        "/admin/products/{product_id}/attributes",
        "/admin/product-attribute-values/{mapping_id}",
    }
    assert expected_paths.issubset(set(paths.keys()))
    assert "post" in paths["/admin/attributes"]
    assert "get" in paths["/admin/attributes"]
    assert "get" in paths["/admin/attributes/{attribute_id}"]
    assert "patch" in paths["/admin/attributes/{attribute_id}"]
    assert "delete" in paths["/admin/attributes/{attribute_id}"]
    assert "post" in paths["/admin/attributes/{attribute_id}/values"]
    assert "get" in paths["/admin/attributes/{attribute_id}/values"]
    assert "get" in paths["/admin/attribute-values/{value_id}"]
    assert "patch" in paths["/admin/attribute-values/{value_id}"]
    assert "delete" in paths["/admin/attribute-values/{value_id}"]
    assert "post" in paths["/admin/products/{product_id}/attributes"]
    assert "get" in paths["/admin/products/{product_id}/attributes"]
    assert "patch" in paths["/admin/product-attribute-values/{mapping_id}"]
    assert "delete" in paths["/admin/product-attribute-values/{mapping_id}"]

    components = schema["components"]["schemas"]
    for schema_name in (
        "AttributeMasterCreate",
        "AttributeMasterUpdate",
        "AttributeMasterResponse",
        "AttributeMasterDetailResponse",
        "AttributeValueCreate",
        "AttributeValueUpdate",
        "AttributeValueResponse",
        "ProductAttributeMappingCreate",
        "ProductAttributeMappingUpdate",
        "ProductAttributeMappingResponse",
        "PublicProductAttributeResponse",
        "CartAttributeSelectionCreate",
    ):
        assert schema_name in components


@pytest.mark.asyncio
async def test_checkout_enforces_aggregate_stock_after_stock_drop_and_cart_line_delete_and_item_delete(attr_test_env):
    session_factory, _ = attr_test_env
    ctx = await _seed_actors_and_products(session_factory)
    admin_headers = ctx["admin_headers"]
    buyer_headers = ctx["buyer_headers"]
    prod_candle = ctx["prod_candle"]  # stock = 5
    prod_lamp = ctx["prod_lamp"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        color = (await client.post("/admin/attributes", json={"attribute_name": "Color", "type": "DROPDOWN"}, headers=admin_headers)).json()
        red = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Red"}, headers=admin_headers)).json()
        black = (await client.post(f"/admin/attributes/{color['id']}/values", json={"value": "Black"}, headers=admin_headers)).json()

        await client.post(
            f"/admin/products/{prod_candle.id}/attributes",
            json={"attribute_master_id": color["id"], "value_id": red["id"]},
            headers=admin_headers,
        )
        await client.post(
            f"/admin/products/{prod_candle.id}/attributes",
            json={"attribute_master_id": color["id"], "value_id": black["id"]},
            headers=admin_headers,
        )
        await client.post(
            f"/admin/products/{prod_lamp.id}/attributes",
            json={"attribute_master_id": color["id"], "value_id": black["id"]},
            headers=admin_headers,
        )

        # Add 2 Red + 2 Black = 4 total (stock is 5)
        l_red = (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 2,
                    "selected_attributes": [{"attribute_id": color["id"], "value_id": red["id"]}],
                },
                headers=buyer_headers,
            )
        ).json()
        l_black = (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 2,
                    "selected_attributes": [{"attribute_id": color["id"], "value_id": black["id"]}],
                },
                headers=buyer_headers,
            )
        ).json()

        # Ambiguous PUT /cart/{item_id} blocked when 2 variants exist; specific line PUT works
        assert (
            await client.put(
                f"/cart/{prod_candle.id}",
                json={"quantity": 1},
                headers=buyer_headers,
            )
        ).status_code == 400
        assert (
            await client.put(
                f"/cart/items/{l_black['id']}",
                json={"quantity": 2},
                headers=buyer_headers,
            )
        ).status_code == 200

        # Reduce product stock to 3 -> aggregate cart qty (4) now exceeds stock (3) -> checkout fails!
        assert (
            await client.put(
                f"/items/{prod_candle.id}",
                json={"stock": 3},
                headers=admin_headers,
            )
        ).status_code == 200
        failed_order = await client.post("/orders/", headers=buyer_headers)
        assert failed_order.status_code == 400
        assert "Insufficient stock" in failed_order.json()["detail"]

        # Remove just the Black line via DELETE /cart/items/{cart_item_id} -> remaining qty=2 <= 3 -> checkout succeeds!
        assert (
            await client.delete(
                f"/cart/items/{l_black['id']}",
                headers=buyer_headers,
            )
        ).status_code == 204
        ok_order = await client.post("/orders/", headers=buyer_headers)
        assert ok_order.status_code == 201
        assert len(ok_order.json()["items"]) == 1
        assert ok_order.json()["items"][0]["selected_attributes"][0]["value"] == "Red"

        # Verify inactive attribute rejects new cart selection
        assert (
            await client.patch(
                f"/admin/attributes/{color['id']}",
                json={"is_active": False},
                headers=admin_headers,
            )
        ).status_code == 200
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": prod_candle.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": color["id"], "value_id": red["id"]}],
                },
                headers=buyer_headers,
            )
        ).status_code == 400

        # Deleting product without order history cascades its product_attribute_values mappings
        assert (await client.delete(f"/items/{prod_lamp.id}", headers=admin_headers)).status_code == 204

    async with session_factory() as db:
        leftover_mappings = (
            await db.execute(
                select(func.count())
                .select_from(ProductAttributeValue)
                .where(ProductAttributeValue.product_id == prod_lamp.id)
            )
        ).scalar_one()
        assert leftover_mappings == 0
