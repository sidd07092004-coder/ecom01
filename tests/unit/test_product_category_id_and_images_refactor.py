import io

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import event, func, select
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
    ProductAttributeValue,
    ProductImage,
    User,
)


def _make_image_bytes(fmt: str = "PNG", color: tuple[int, int, int] = (30, 140, 210)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=color).save(buf, format=fmt)
    return buf.getvalue()


@pytest_asyncio.fixture
async def product_refactor_env(tmp_path, monkeypatch):
    media_dir = tmp_path / "media"
    monkeypatch.setenv("MEDIA_ROOT", str(media_dir))
    monkeypatch.setenv("MEDIA_BASE_URL", "http://test")
    monkeypatch.setenv("MAX_IMAGE_UPLOAD_BYTES", str(5 * 1024 * 1024))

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
        yield session_factory, engine, media_dir
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_actors(session_factory):
    async with session_factory() as db:
        admin = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Admin",
            Phone_Number=None,
            is_admin=True,
        )
        buyer = User(
            email="buyer@example.com",
            hashed_password=hash_password("buyerpass"),
            Name="Buyer",
            Phone_Number="9990001112",
            is_admin=False,
        )
        cat_wall = Category(name="Wall Decor", slug="wall-decor")
        cat_home = Category(name="Home Decor", slug="custom-home-slug")
        cat_empty = Category(name="Seasonal Crafts", slug="seasonal-crafts")
        db.add_all([admin, buyer, cat_wall, cat_home, cat_empty])
        await db.commit()
        await db.refresh(cat_wall)
        await db.refresh(cat_home)
        await db.refresh(cat_empty)

    return {
        "admin_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'admin@example.com', 'is_admin': True})}"
        },
        "buyer_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'buyer@example.com', 'is_admin': False})}"
        },
        "cat_wall": cat_wall,
        "cat_home": cat_home,
        "cat_empty": cat_empty,
    }


@pytest.mark.asyncio
async def test_product_create_and_update_category_id_enforcement(product_refactor_env):
    session_factory, _, _ = product_refactor_env
    ctx = await _seed_actors(session_factory)
    admin_headers = ctx["admin_headers"]
    cat_wall = ctx["cat_wall"]
    cat_home = ctx["cat_home"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Valid product creation with category_id only
        create_resp = await client.post(
            "/items/",
            json={
                "name": "Decorative Wall Hanging",
                "description": "Handcrafted wall hanging",
                "price": 1500,
                "is_featured": False,
                "stock": 20,
                "category_id": cat_wall.id,
            },
            headers=admin_headers,
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        assert created["name"] == "Decorative Wall Hanging"
        assert created["category_id"] == cat_wall.id
        assert created["category"] == "Wall Decor"
        assert created["category_name"] == "Wall Decor"
        assert created["category_details"] == {
            "id": cat_wall.id,
            "name": "Wall Decor",
            "slug": "wall-decor",
        }
        assert created["images"] == []
        assert created["primary_image_url"] is None
        assert created["image"] is None

        # 2. Reject missing category_id
        missing_cat_resp = await client.post(
            "/items/",
            json={"name": "No Category", "price": 100, "stock": 5},
            headers=admin_headers,
        )
        assert missing_cat_resp.status_code == 422

        # 3. Reject nonexistent category_id without auto-creating a Category row
        nonexistent_resp = await client.post(
            "/items/",
            json={"name": "Bad Cat", "price": 100, "stock": 5, "category_id": 999999},
            headers=admin_headers,
        )
        assert nonexistent_resp.status_code == 404

        # 4. Reject deprecated category string and image URL on create
        assert (
            await client.post(
                "/items/",
                json={
                    "name": "Legacy Field Cat",
                    "price": 100,
                    "stock": 5,
                    "category_id": cat_wall.id,
                    "category": "Wall Decor",
                },
                headers=admin_headers,
            )
        ).status_code == 422
        assert (
            await client.post(
                "/items/",
                json={
                    "name": "Legacy Field Img",
                    "price": 100,
                    "stock": 5,
                    "category_id": cat_wall.id,
                    "image": "https://example.com/bad.jpg",
                },
                headers=admin_headers,
            )
        ).status_code == 422

        # 5. Update name only -> omitted category_id and other fields remain unchanged
        upd_name = await client.put(
            f"/items/{created['id']}",
            json={"name": "Updated Decorative Wall Hanging"},
            headers=admin_headers,
        )
        assert upd_name.status_code == 200
        assert upd_name.json()["name"] == "Updated Decorative Wall Hanging"
        assert upd_name.json()["price"] == 1500
        assert upd_name.json()["category_id"] == cat_wall.id
        assert upd_name.json()["category"] == "Wall Decor"

        # 6. Update category_id only -> reflects new Category immediately
        upd_cat = await client.put(
            f"/items/{created['id']}",
            json={"category_id": cat_home.id},
            headers=admin_headers,
        )
        assert upd_cat.status_code == 200
        assert upd_cat.json()["category_id"] == cat_home.id
        assert upd_cat.json()["category"] == "Home Decor"
        assert upd_cat.json()["category_name"] == "Home Decor"
        assert upd_cat.json()["category_details"]["slug"] == "custom-home-slug"

        # 7. Update category_id and price together
        upd_both = await client.put(
            f"/items/{created['id']}",
            json={"category_id": cat_wall.id, "price": 1800},
            headers=admin_headers,
        )
        assert upd_both.status_code == 200
        assert upd_both.json()["price"] == 1800
        assert upd_both.json()["category_id"] == cat_wall.id
        assert upd_both.json()["category"] == "Wall Decor"

        # 8. Reject nonexistent category_id, explicit null scalar fields, and forbidden legacy fields on update
        assert (
            await client.put(
                f"/items/{created['id']}",
                json={"category_id": 999999},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.put(
                f"/items/{created['id']}",
                json={"name": None},
                headers=admin_headers,
            )
        ).status_code == 422
        assert (
            await client.put(
                f"/items/{created['id']}",
                json={"category": "Home Decor"},
                headers=admin_headers,
            )
        ).status_code == 422
        assert (
            await client.put(
                f"/items/{created['id']}",
                json={"image": "https://example.com/nope.jpg"},
                headers=admin_headers,
            )
        ).status_code == 422

        # 9. Explicit category_id=None clears nullable relationship cleanly (differs from omitted)
        clear_cat = await client.put(
            f"/items/{created['id']}",
            json={"category_id": None},
            headers=admin_headers,
        )
        assert clear_cat.status_code == 200
        assert clear_cat.json()["category_id"] is None
        assert clear_cat.json()["category"] is None
        assert clear_cat.json()["category_name"] is None
        assert clear_cat.json()["category_details"] is None

    async with session_factory() as db:
        cat_count = (await db.execute(select(func.count(Category.id)))).scalar_one()
        assert cat_count == 3


@pytest.mark.asyncio
async def test_all_product_get_endpoints_use_category_rel_and_avoid_n_plus_1(
    product_refactor_env,
):
    session_factory, engine, _ = product_refactor_env
    ctx = await _seed_actors(session_factory)
    admin_headers = ctx["admin_headers"]
    cat_wall = ctx["cat_wall"]
    cat_home = ctx["cat_home"]
    cat_empty = ctx["cat_empty"]

    # Seed products including stale items.category strings & one unlinked legacy item
    async with session_factory() as db:
        p1 = Item(
            name="Carved Mirror",
            description="Teak mirror",
            price=2500.0,
            stock=4,
            category="Stale Mirror String",
            category_id=cat_wall.id,
            is_featured=True,
        )
        p2 = Item(
            name="Table Tray",
            description="Inlay wooden tray",
            price=950.0,
            stock=9,
            category="Stale Tray String",
            category_id=cat_home.id,
            is_featured=True,
        )
        p_unlinked = Item(
            name="Orphan Vintage Bowl",
            description="Uncategorized",
            price=400.0,
            stock=2,
            category="Legacy Unlinked String",
            category_id=None,
            is_featured=False,
        )
        db.add_all([p1, p2, p_unlinked])
        await db.commit()
        await db.refresh(p1)
        await db.refresh(p2)
        await db.refresh(p_unlinked)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Categories list comes from categories table, sorted alphabetically
        cats_resp = await client.get("/items/products/categories")
        assert cats_resp.status_code == 200
        assert cats_resp.json() == ["Home Decor", "Seasonal Crafts", "Wall Decor"]

        # Verify ALL product GET endpoints read category from category_rel (never stale items.category)
        # and return null category fields for unlinked product
        for url in (
            "/items/products",
            f"/items/{p1.id}",
            "/items/homepage/latest",
            "/items/homepage/featured",
            "/items/admin_stock",
            "/public/products",
            f"/public/products/{p1.id}",
        ):
            headers = admin_headers if url == "/items/admin_stock" else None
            resp = await client.get(url, headers=headers)
            assert resp.status_code == 200
            body = resp.json()
            p1_out = body if isinstance(body, dict) else next(p for p in body if p["id"] == p1.id)
            assert p1_out["category_id"] == cat_wall.id
            assert p1_out["category"] == "Wall Decor"
            assert p1_out["category_name"] == "Wall Decor"
            assert p1_out["category_details"] == {
                "id": cat_wall.id,
                "name": "Wall Decor",
                "slug": "wall-decor",
            }
            if isinstance(body, list):
                unlinked_rows = [p for p in body if p["id"] == p_unlinked.id]
                if unlinked_rows:
                    assert unlinked_rows[0]["category_id"] is None
                    assert unlinked_rows[0]["category"] is None
                    assert unlinked_rows[0]["category_name"] is None
                    assert unlinked_rows[0]["category_details"] is None

        # Search checks Category.name and Category.slug (NOT stale Item.category string)
        by_slug_search = await client.get("/items/products/search?q=custom-home-slug")
        assert [p["id"] for p in by_slug_search.json()] == [p2.id]

        stale_search = await client.get("/items/products/search?q=Stale%20Mirror%20String")
        assert stale_search.json() == []

        admin_slug_search = await client.get(
            "/admin/products/search?q=custom-home-slug", headers=admin_headers
        )
        assert [p["id"] for p in admin_slug_search.json()] == [p2.id]

        # /items/products/{category} matches Category name or slug, not stale items.category
        by_cat_name = await client.get("/items/products/wall%20decor")
        assert [p["id"] for p in by_cat_name.json()] == [p1.id]

        by_cat_slug = await client.get("/items/products/custom-home-slug")
        assert [p["id"] for p in by_cat_slug.json()] == [p2.id]

        assert (await client.get("/items/products/Stale%20Mirror%20String")).json() == []
        assert (await client.get("/items/products/Legacy%20Unlinked%20String")).json() == []

        # Renaming category immediately updates product responses, public endpoints, search & /products/categories
        rename_resp = await client.patch(
            f"/admin/categories/{cat_wall.id}",
            json={"name": "Heritage Wall Art"},
            headers=admin_headers,
        )
        assert rename_resp.status_code == 200
        assert rename_resp.json()["slug"] == "heritage-wall-art"

        p1_after_rename = (await client.get(f"/public/products/{p1.id}")).json()
        assert p1_after_rename["category"] == "Heritage Wall Art"
        assert p1_after_rename["category_name"] == "Heritage Wall Art"
        assert p1_after_rename["category_details"]["slug"] == "heritage-wall-art"
        assert (await client.get("/items/products/categories")).json() == [
            "Heritage Wall Art",
            "Home Decor",
            "Seasonal Crafts",
        ]
        assert [
            p["id"] for p in (await client.get("/items/products/heritage-wall-art")).json()
        ] == [p1.id]

        pub_cats = await client.get("/public/categories")
        wall_cat_pub = next(c for c in pub_cats.json() if c["id"] == cat_wall.id)
        assert wall_cat_pub["products"][0]["category"] == "Heritage Wall Art"
        assert wall_cat_pub["products"][0]["category_name"] == "Heritage Wall Art"

        # Add more products to confirm no N+1 queries across multi-product endpoints
        extra_ids = []
        for idx in range(5):
            r = await client.post(
                "/items/",
                json={
                    "name": f"Wall Item {idx}",
                    "price": 100.0 + idx,
                    "stock": 5,
                    "category_id": cat_empty.id,
                },
                headers=admin_headers,
            )
            assert r.status_code == 201
            extra_ids.append(r.json()["id"])

        for endpoint, headers in (
            ("/items/products", None),
            ("/items/admin_stock", admin_headers),
            ("/public/products", None),
        ):
            query_count = 0

            def _count(_conn, _cursor, _stmt, _params, _ctx, _execmany):
                nonlocal query_count
                query_count += 1

            event.listen(engine.sync_engine, "before_cursor_execute", _count)
            try:
                resp = await client.get(endpoint, headers=headers)
                assert resp.status_code == 200
                assert len(resp.json()) >= 8
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", _count)
            assert query_count <= 7


@pytest.mark.asyncio
async def test_two_step_product_create_and_multi_image_gallery_workflow(
    product_refactor_env,
):
    session_factory, _, media_dir = product_refactor_env
    ctx = await _seed_actors(session_factory)
    admin_headers = ctx["admin_headers"]
    cat_wall = ctx["cat_wall"]

    png_1 = _make_image_bytes("PNG", (200, 10, 10))
    webp_2 = _make_image_bytes("WEBP", (10, 200, 10))
    jpeg_3 = _make_image_bytes("JPEG", (10, 10, 200))
    png_rep = _make_image_bytes("PNG", (220, 220, 10))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Step 1: Create product without images
        created = (
            await client.post(
                "/items/",
                json={
                    "name": "Decorative Wall Hanging",
                    "description": "Handcrafted piece",
                    "price": 1500,
                    "is_featured": True,
                    "stock": 20,
                    "category_id": cat_wall.id,
                },
                headers=admin_headers,
            )
        ).json()
        pid = created["id"]
        assert created["images"] == []
        assert created["primary_image_url"] is None
        assert created["image"] is None

        # Step 2: Upload first image (no explicit is_primary) -> auto becomes primary
        up1 = await client.post(
            f"/admin/products/{pid}/images",
            files={"file": ("front.png", png_1, "image/png")},
            data={"sort_order": "0"},
            headers=admin_headers,
        )
        assert up1.status_code == 201
        img1 = up1.json()
        assert img1["is_primary"] is True

        # Step 3: Upload additional images -> keeps first as primary
        up2 = await client.post(
            f"/admin/products/{pid}/images",
            files={"file": ("detail.webp", webp_2, "image/webp")},
            data={"sort_order": "2"},
            headers=admin_headers,
        )
        up3 = await client.post(
            f"/admin/products/{pid}/images",
            files={"file": ("angle.jpg", jpeg_3, "image/jpeg")},
            data={"sort_order": "1"},
            headers=admin_headers,
        )
        assert up2.status_code == 201 and up2.json()["is_primary"] is False
        assert up3.status_code == 201 and up3.json()["is_primary"] is False
        img2, img3 = up2.json(), up3.json()

        # Verify unsupported file rejected
        assert (
            await client.post(
                f"/admin/products/{pid}/images",
                files={"file": ("bad.svg", b"<svg></svg>", "image/svg+xml")},
                headers=admin_headers,
            )
        ).status_code == 415

        # Verify ordering: primary first, then sort_order asc
        pub = (await client.get(f"/public/products/{pid}")).json()
        assert [i["id"] for i in pub["images"]] == [img1["id"], img3["id"], img2["id"]]
        assert pub["primary_image_url"] == img1["image_url"]
        assert pub["image"] == img1["image_url"]

        # Switch primary to img2
        promote = await client.put(
            f"/admin/products/{pid}/images/{img2['id']}",
            data={"is_primary": "true"},
            headers=admin_headers,
        )
        assert promote.status_code == 200 and promote.json()["is_primary"] is True

        item_after_promote = (await client.get(f"/items/{pid}")).json()
        assert item_after_promote["primary_image_url"] == img2["image_url"]
        assert item_after_promote["image"] == img2["image_url"]
        assert [i["id"] for i in item_after_promote["images"]] == [
            img2["id"],
            img1["id"],
            img3["id"],
        ]

        # Replace img3 file -> deletes old physical file and updates URL
        img3_old_file = media_dir / "products" / img3["image_url"].rsplit("/", 1)[-1]
        assert img3_old_file.exists()
        rep = await client.put(
            f"/admin/products/{pid}/images/{img3['id']}",
            files={"file": ("angle_v2.png", png_rep, "image/png")},
            headers=admin_headers,
        )
        assert rep.status_code == 200
        img3_new_url = rep.json()["image_url"]
        img3_new_file = media_dir / "products" / img3_new_url.rsplit("/", 1)[-1]
        assert img3_new_file.exists()
        assert not img3_old_file.exists()

        # Delete non-primary img1 -> keeps img2 as primary, cleans up file
        img1_file = media_dir / "products" / img1["image_url"].rsplit("/", 1)[-1]
        assert img1_file.exists()
        assert (
            await client.delete(
                f"/admin/products/{pid}/images/{img1['id']}", headers=admin_headers
            )
        ).status_code == 204
        assert not img1_file.exists()
        assert (await client.get(f"/public/products/{pid}")).json()["primary_image_url"] == img2[
            "image_url"
        ]

        # Delete primary img2 -> promotes img3 (remaining lowest sort_order) as primary
        img2_file = media_dir / "products" / img2["image_url"].rsplit("/", 1)[-1]
        assert (
            await client.delete(
                f"/admin/products/{pid}/images/{img2['id']}", headers=admin_headers
            )
        ).status_code == 204
        assert not img2_file.exists()

        pub_final = (await client.get(f"/public/products/{pid}")).json()
        assert pub_final["primary_image_url"] == img3_new_url
        assert pub_final["image"] == img3_new_url
        assert [i["id"] for i in pub_final["images"]] == [img3["id"]]
        assert pub_final["images"][0]["is_primary"] is True

    # Historical product with legacy items.image fallback and zero ProductImage records
    async with session_factory() as db:
        legacy_prod = Item(
            name="Historical Product",
            description="Pre-gallery item",
            price=500.0,
            stock=3,
            category="Stale String",
            category_id=cat_wall.id,
            image="https://legacy.cdn.example/old-photo.jpg",
        )
        db.add(legacy_prod)
        await db.commit()
        await db.refresh(legacy_prod)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        legacy_out = (await client.get(f"/public/products/{legacy_prod.id}")).json()
        assert legacy_out["images"] == []
        assert legacy_out["primary_image_url"] == "https://legacy.cdn.example/old-photo.jpg"
        assert legacy_out["image"] == "https://legacy.cdn.example/old-photo.jpg"

        # Does not create synthetic ProductImage rows for legacy external URLs
        async with session_factory() as db:
            rows = (
                await db.execute(
                    select(ProductImage).where(ProductImage.product_id == legacy_prod.id)
                )
            ).scalars().all()
            assert rows == []


@pytest.mark.asyncio
async def test_cart_uses_category_rel_and_primary_image_with_legacy_fallback_and_attributes(
    product_refactor_env,
):
    session_factory, _, _ = product_refactor_env
    ctx = await _seed_actors(session_factory)
    admin_headers = ctx["admin_headers"]
    buyer_headers = ctx["buyer_headers"]
    cat_wall = ctx["cat_wall"]

    png_primary = _make_image_bytes("PNG", (120, 40, 180))
    webp_second = _make_image_bytes("WEBP", (40, 180, 120))

    async with session_factory() as db:
        uploaded_prod = Item(
            name="Gallery Frame",
            description="Frame with uploaded primary",
            price=800.0,
            stock=10,
            category="Stale Legacy Category",
            category_id=cat_wall.id,
            image="https://legacy.cdn.example/stale-frame.jpg",
        )
        legacy_only_prod = Item(
            name="Legacy Mirror",
            description="Mirror without uploaded images",
            price=600.0,
            stock=10,
            category="Stale Mirror Category",
            category_id=cat_wall.id,
            image="https://legacy.cdn.example/mirror.jpg",
        )
        unlinked_prod = Item(
            name="Uncategorized Piece",
            description="No category assigned",
            price=300.0,
            stock=10,
            category="Should Not Leak",
            category_id=None,
            image=None,
        )
        attr = AttributeMaster(attribute_name="Finish", type="DROPDOWN", is_active=True)
        db.add_all([uploaded_prod, legacy_only_prod, unlinked_prod, attr])
        await db.flush()
        val_matte = AttributeMasterValue(attribute_master_id=attr.id, value="Matte", is_active=True)
        val_gloss = AttributeMasterValue(attribute_master_id=attr.id, value="Gloss", is_active=True)
        db.add_all([val_matte, val_gloss])
        await db.flush()
        db.add_all(
            [
                ProductAttributeValue(
                    product_id=uploaded_prod.id,
                    attribute_master_id=attr.id,
                    value_id=val_matte.id,
                ),
                ProductAttributeValue(
                    product_id=uploaded_prod.id,
                    attribute_master_id=attr.id,
                    value_id=val_gloss.id,
                ),
            ]
        )
        await db.commit()
        await db.refresh(uploaded_prod)
        await db.refresh(legacy_only_prod)
        await db.refresh(unlinked_prod)
        await db.refresh(attr)
        await db.refresh(val_matte)
        await db.refresh(val_gloss)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Upload two images for uploaded_prod
        up1 = (
            await client.post(
                f"/admin/products/{uploaded_prod.id}/images",
                files={"file": ("first.png", png_primary, "image/png")},
                headers=admin_headers,
            )
        ).json()
        up2 = (
            await client.post(
                f"/admin/products/{uploaded_prod.id}/images",
                files={"file": ("second.webp", webp_second, "image/webp")},
                headers=admin_headers,
            )
        ).json()

        # Add two distinct attribute variants of uploaded_prod, legacy_only_prod, and unlinked_prod
        add_matte = await client.post(
            "/cart/",
            json={
                "item_id": uploaded_prod.id,
                "quantity": 1,
                "selected_attributes": [{"attribute_id": attr.id, "value_id": val_matte.id}],
            },
            headers=buyer_headers,
        )
        assert add_matte.status_code == 201
        matte_body = add_matte.json()
        assert matte_body["category_id"] == cat_wall.id
        assert matte_body["category"] == "Wall Decor"
        assert matte_body["category_name"] == "Wall Decor"
        assert matte_body["primary_image_url"] == up1["image_url"]
        assert matte_body["image"] == up1["image_url"]
        assert len(matte_body["selected_attributes"]) == 1
        assert matte_body["selected_attributes"][0]["value"] == "Matte"

        # Merge same variant + split different variant still work
        add_gloss = await client.post(
            "/cart/",
            json={
                "item_id": uploaded_prod.id,
                "quantity": 2,
                "selected_attributes": [{"attribute_id": attr.id, "value_id": val_gloss.id}],
            },
            headers=buyer_headers,
        )
        assert add_gloss.status_code == 201
        assert add_gloss.json()["id"] != matte_body["id"]

        await client.post(
            "/cart/",
            json={"item_id": legacy_only_prod.id, "quantity": 1},
            headers=buyer_headers,
        )
        await client.post(
            "/cart/",
            json={"item_id": unlinked_prod.id, "quantity": 1},
            headers=buyer_headers,
        )

        # Rename Category and switch primary product image -> GET /cart/ reflects both immediately
        assert (
            await client.patch(
                f"/admin/categories/{cat_wall.id}",
                json={"name": "Luxury Wall Decor"},
                headers=admin_headers,
            )
        ).status_code == 200
        assert (
            await client.put(
                f"/admin/products/{uploaded_prod.id}/images/{up2['id']}",
                data={"is_primary": "true"},
                headers=admin_headers,
            )
        ).status_code == 200

        cart_resp = await client.get("/cart/", headers=buyer_headers)
        assert cart_resp.status_code == 200
        lines = cart_resp.json()
        assert len(lines) == 4

        gallery_lines = [l for l in lines if l["item_id"] == uploaded_prod.id]
        assert len(gallery_lines) == 2
        for line in gallery_lines:
            assert line["category_id"] == cat_wall.id
            assert line["category"] == "Luxury Wall Decor"
            assert line["category_name"] == "Luxury Wall Decor"
            assert line["primary_image_url"] == up2["image_url"]
            assert line["image"] == up2["image_url"]

        legacy_line = next(l for l in lines if l["item_id"] == legacy_only_prod.id)
        assert legacy_line["category"] == "Luxury Wall Decor"
        assert legacy_line["primary_image_url"] == "https://legacy.cdn.example/mirror.jpg"
        assert legacy_line["image"] == "https://legacy.cdn.example/mirror.jpg"

        unlinked_line = next(l for l in lines if l["item_id"] == unlinked_prod.id)
        assert unlinked_line["category_id"] is None
        assert unlinked_line["category"] is None
        assert unlinked_line["category_name"] is None
        assert unlinked_line["primary_image_url"] is None
        assert unlinked_line["image"] is None


def test_product_openapi_schemas_require_category_id_and_forbid_legacy_inputs():
    schema = app.openapi()
    components = schema["components"]["schemas"]

    item_create = components["ItemCreate"]
    assert "category_id" in item_create.get("required", [])
    assert "category" not in item_create["properties"]
    assert "image" not in item_create["properties"]
    assert item_create.get("additionalProperties") is False

    item_update = components["ItemUpdate"]
    assert "category" not in item_update["properties"]
    assert "image" not in item_update["properties"]
    assert item_update.get("additionalProperties") is False

    for resp_schema_name in ("ItemInDBPublic", "ItemInDBAdmin", "PublicProductResponse"):
        props = components[resp_schema_name]["properties"]
        for field_name in (
            "category",
            "category_name",
            "category_id",
            "category_details",
            "image",
            "primary_image_url",
            "images",
        ):
            assert field_name in props

    upload_body = schema["paths"]["/admin/products/{product_id}/images"]["post"]["requestBody"]
    assert "multipart/form-data" in upload_body["content"]
