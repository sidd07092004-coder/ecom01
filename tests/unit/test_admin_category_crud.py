import io

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import CartItem, Category, Item, Order, OrderItem, User
from src.services.category_service import (
    _find_unique_slug,
    generate_unique_category_slug,
    is_category_slug_taken,
    normalize_slug,
    slugify_category_name,
)


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (120, 40, 200)).save(buf, format="PNG")
    return buf.getvalue()


@pytest_asyncio.fixture
async def category_crud_env(tmp_path, monkeypatch):
    media_dir = tmp_path / "media"
    monkeypatch.setenv("MEDIA_ROOT", str(media_dir))
    monkeypatch.setenv("MEDIA_BASE_URL", "http://test")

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
        yield session_factory, media_dir
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_users(session_factory):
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
            Phone_Number="9998887776",
            is_admin=False,
        )
        db.add_all([admin, buyer])
        await db.commit()
        await db.refresh(admin)
        await db.refresh(buyer)

    return {
        "admin": admin,
        "buyer": buyer,
        "admin_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'admin@example.com', 'is_admin': True})}"
        },
        "buyer_headers": {
            "Authorization": f"Bearer {create_access_token({'email': 'buyer@example.com', 'is_admin': False})}"
        },
    }


@pytest.mark.asyncio
async def test_admin_category_crud_create_list_detail_update_and_conflicts(category_crud_env):
    session_factory, media_dir = category_crud_env
    actors = await _seed_users(session_factory)
    admin_headers = actors["admin_headers"]
    buyer_headers = actors["buyer_headers"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Non-admin & unauthenticated rejected
        assert (
            await client.post("/admin/categories", json={"name": "Decor"})
        ).status_code in (401, 403)
        assert (
            await client.post(
                "/admin/categories", json={"name": "Decor"}, headers=buyer_headers
            )
        ).status_code == 403
        assert (
            await client.get("/admin/categories", headers=buyer_headers)
        ).status_code == 403
        assert (
            await client.patch(
                "/admin/categories/1", json={"name": "X"}, headers=buyer_headers
            )
        ).status_code == 403
        assert (
            await client.delete("/admin/categories/1", headers=buyer_headers)
        ).status_code == 403

        # Create with explicit slug & normalized whitespace
        c1 = await client.post(
            "/admin/categories",
            json={"name": "  Home Decor  ", "slug": "home-decor"},
            headers=admin_headers,
        )
        assert c1.status_code == 201
        c1_body = c1.json()
        assert c1_body["name"] == "Home Decor"
        assert c1_body["slug"] == "home-decor"
        assert c1_body["product_count"] == 0
        assert c1_body["primary_image_url"] is None
        assert "created_at" in c1_body and "updated_at" in c1_body

        # Auto-generated slug when omitted
        c2 = await client.post(
            "/admin/categories",
            json={"name": "Brass Lamps"},
            headers=admin_headers,
        )
        assert c2.status_code == 201
        assert c2.json()["slug"] == "brass-lamps"

        # Case-insensitive duplicate name rejected with 409
        dup_name = await client.post(
            "/admin/categories",
            json={"name": "home decor"},
            headers=admin_headers,
        )
        assert dup_name.status_code == 409

        # Duplicate slug rejected with 409
        dup_slug = await client.post(
            "/admin/categories",
            json={"name": "Different Name", "slug": "home-decor"},
            headers=admin_headers,
        )
        assert dup_slug.status_code == 409

        # Upload category image to c1 to verify list/detail image fields
        png_bytes = _make_png_bytes()
        img_up = await client.post(
            f"/admin/categories/{c1_body['id']}/images",
            files={"file": ("cat.png", png_bytes, "image/png")},
            headers=admin_headers,
        )
        assert img_up.status_code == 201
        img_url = img_up.json()["image_url"]

        # List includes product_count & primary_image_url
        listed = await client.get("/admin/categories", headers=admin_headers)
        assert listed.status_code == 200
        assert len(listed.json()) == 2
        c1_listed = next(c for c in listed.json() if c["id"] == c1_body["id"])
        assert c1_listed["primary_image_url"] == img_url
        assert "storage_key" not in str(listed.json())

        # Detail includes images & product_count; missing returns 404
        detail = await client.get(
            f"/admin/categories/{c1_body['id']}", headers=admin_headers
        )
        assert detail.status_code == 200
        assert len(detail.json()["images"]) == 1
        assert detail.json()["images"][0]["image_url"] == img_url
        assert "storage_key" not in str(detail.json())
        assert (
            await client.get("/admin/categories/999999", headers=admin_headers)
        ).status_code == 404

        # Conflict checks on PATCH & 404 on missing
        assert (
            await client.patch(
                "/admin/categories/999999",
                json={"name": "Nope"},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.patch(
                f"/admin/categories/{c2.json()['id']}",
                json={"name": "HOME DECOR"},
                headers=admin_headers,
            )
        ).status_code == 409
        assert (
            await client.patch(
                f"/admin/categories/{c2.json()['id']}",
                json={"slug": "home-decor"},
                headers=admin_headers,
            )
        ).status_code == 409

        # Partial update on c2
        upd_c2 = await client.patch(
            f"/admin/categories/{c2.json()['id']}",
            json={"name": "Artisan Lamps", "slug": "artisan-lamps"},
            headers=admin_headers,
        )
        assert upd_c2.status_code == 200
        assert upd_c2.json()["id"] == c2.json()["id"]
        assert upd_c2.json()["name"] == "Artisan Lamps"
        assert upd_c2.json()["slug"] == "artisan-lamps"

        # Delete unused category c1 cleans up category image file too
        saved_filename = img_url.rsplit("/", 1)[-1]
        assert (media_dir / "categories" / saved_filename).exists()
        del_c1 = await client.delete(
            f"/admin/categories/{c1_body['id']}", headers=admin_headers
        )
        assert del_c1.status_code == 204
        assert not (media_dir / "categories" / saved_filename).exists()
        assert (
            await client.delete("/admin/categories/999999", headers=admin_headers)
        ).status_code == 404


@pytest.mark.asyncio
async def test_category_rename_syncs_products_delete_blocks_when_linked_and_product_sync_rules(
    category_crud_env,
):
    session_factory, media_dir = category_crud_env
    actors = await _seed_users(session_factory)
    admin_headers = actors["admin_headers"]
    buyer_headers = actors["buyer_headers"]

    png_bytes = _make_png_bytes()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        cat_a = (
            await client.post(
                "/admin/categories",
                json={"name": "Clothing"},
                headers=admin_headers,
            )
        ).json()
        cat_b = (
            await client.post(
                "/admin/categories",
                json={"name": "Ceramics"},
                headers=admin_headers,
            )
        ).json()

        # 1. Legacy category string on product create rejected; create by category_id -> links to Clothing
        legacy_cat_create = await client.post(
            "/items/",
            json={
                "name": "Legacy Kurta",
                "description": "Silk kurta",
                "price": 100.0,
                "stock": 5,
                "category": "clothing",
            },
            headers=admin_headers,
        )
        assert legacy_cat_create.status_code == 422

        prod_a = await client.post(
            "/items/",
            json={
                "name": "Kurta",
                "description": "Silk kurta",
                "price": 100.0,
                "stock": 5,
                "category_id": cat_a["id"],
            },
            headers=admin_headers,
        )
        assert prod_a.status_code == 201
        assert prod_a.json()["category_id"] == cat_a["id"]
        assert prod_a.json()["category"] == "Clothing"
        assert prod_a.json()["category_name"] == "Clothing"

        # 2. Create second product by category_id -> resolves Clothing name
        prod_b = await client.post(
            "/items/",
            json={
                "name": "Dupatta",
                "description": "Cotton dupatta",
                "price": 50.0,
                "stock": 8,
                "category_id": cat_a["id"],
            },
            headers=admin_headers,
        )
        assert prod_b.status_code == 201
        assert prod_b.json()["category_id"] == cat_a["id"]
        assert prod_b.json()["category"] == "Clothing"

        # 3. Nonexistent category_id rejected with 404
        bad_prod = await client.post(
            "/items/",
            json={
                "name": "Missing Category Item",
                "description": "Should fail",
                "price": 10.0,
                "stock": 2,
                "category_id": 999999,
            },
            headers=admin_headers,
        )
        assert bad_prod.status_code == 404

        # Valid category_id for Ceramics succeeds
        prod_c = await client.post(
            "/items/",
            json={
                "name": "Clay Mug",
                "description": "Stoneware mug",
                "price": 30.0,
                "stock": 4,
                "category_id": cat_b["id"],
            },
            headers=admin_headers,
        )
        assert prod_c.status_code == 201

        # Upload a product image on prod_a and add prod_a to cart & order
        prod_img = await client.post(
            f"/admin/products/{prod_a.json()['id']}/images",
            files={"file": ("kurta.png", png_bytes, "image/png")},
            headers=admin_headers,
        )
        assert prod_img.status_code == 201
        prod_img_name = prod_img.json()["image_url"].rsplit("/", 1)[-1]

        assert (
            await client.post(
                "/cart/",
                json={"item_id": prod_a.json()["id"], "quantity": 1},
                headers=buyer_headers,
            )
        ).status_code == 201

        # 4. Deleting Clothing while 2 products are linked returns 409 & preserves everything
        blocked_del = await client.delete(
            f"/admin/categories/{cat_a['id']}", headers=admin_headers
        )
        assert blocked_del.status_code == 409
        assert "reassign" in blocked_del.json()["detail"].lower()

        # 5. Renaming Clothing -> Fashion updates linked products' category relationship responses & compatibility mirror
        renamed = await client.patch(
            f"/admin/categories/{cat_a['id']}",
            json={"name": "Fashion", "slug": "fashion"},
            headers=admin_headers,
        )
        assert renamed.status_code == 200
        assert renamed.json()["product_count"] == 2

        got_a = (await client.get(f"/items/{prod_a.json()['id']}")).json()
        got_b = (await client.get(f"/items/{prod_b.json()['id']}")).json()
        assert got_a["category_id"] == cat_a["id"]
        assert got_a["category"] == "Fashion"
        assert got_a["category_name"] == "Fashion"
        assert got_b["category_id"] == cat_a["id"]
        assert got_b["category"] == "Fashion"

        # Cart continues working with renamed category
        cart_items = (await client.get("/cart/", headers=buyer_headers)).json()
        assert len(cart_items) == 1 and cart_items[0]["item_id"] == prod_a.json()["id"]
        assert cart_items[0]["category"] == "Fashion"
        assert cart_items[0]["category_id"] == cat_a["id"]

        # 6. PUT /items/{id} rejects legacy category string (422) and nonexistent category_id (404)
        bad_upd = await client.put(
            f"/items/{prod_a.json()['id']}",
            json={"category": "Ceramics", "category_id": cat_a["id"]},
            headers=admin_headers,
        )
        assert bad_upd.status_code == 422
        missing_cat_upd = await client.put(
            f"/items/{prod_a.json()['id']}",
            json={"category_id": 999999},
            headers=admin_headers,
        )
        assert missing_cat_upd.status_code == 404

        # Reassign prod_a and clear prod_b category_id -> then delete Fashion category cleanly
        assert (
            await client.put(
                f"/items/{prod_a.json()['id']}",
                json={"category_id": cat_b["id"]},
                headers=admin_headers,
            )
        ).json()["category"] == "Ceramics"

        cleared_b = await client.put(
            f"/items/{prod_b.json()['id']}",
            json={"category_id": None},
            headers=admin_headers,
        )
        assert cleared_b.status_code == 200
        assert cleared_b.json()["category"] is None
        assert cleared_b.json()["category_name"] is None
        assert cleared_b.json()["category_details"] is None
        assert cleared_b.json()["category_id"] is None

        # Now Fashion has 0 products -> DELETE succeeds and product image on prod_a stays intact!
        del_fashion = await client.delete(
            f"/admin/categories/{cat_a['id']}", headers=admin_headers
        )
        assert del_fashion.status_code == 204
        assert (media_dir / "products" / prod_img_name).exists()

    async with session_factory() as db:
        remaining_cats = (await db.execute(select(Category))).scalars().all()
        assert [c.name for c in remaining_cats] == ["Ceramics"]
        items = (await db.execute(select(Item).order_by(Item.id))).scalars().all()
        assert [(i.name, i.category, i.category_id) for i in items] == [
            ("Kurta", "Ceramics", cat_b["id"]),
            ("Dupatta", None, None),
            ("Clay Mug", "Ceramics", cat_b["id"]),
        ]


@pytest.mark.asyncio
async def test_slug_generation_and_uniqueness_helpers(category_crud_env):
    session_factory, _ = category_crud_env

    assert normalize_slug("  Home Decor  ") == "home-decor"
    assert normalize_slug("---Indian & Wall_Decor!!---") == "indian-wall-decor"
    assert normalize_slug("  UPPER   Case 123  ") == "upper-case-123"
    assert normalize_slug("   !!!   ") == ""

    assert slugify_category_name("Brass Lamps & Diyas!") == "brass-lamps-diyas"
    assert slugify_category_name("---Leading & Trailing---") == "leading-trailing"
    assert slugify_category_name("") == "category"
    assert slugify_category_name("@@@ ### !!!") == "category"

    async with session_factory() as db:
        cat_one = Category(name="Home Decor", slug="home-decor")
        cat_two = Category(name="Home Decor Two", slug="home-decor-2")
        cat_default = Category(name="Symbols", slug="category")
        db.add_all([cat_one, cat_two, cat_default])
        await db.commit()
        await db.refresh(cat_one)
        await db.refresh(cat_two)
        await db.refresh(cat_default)

        assert await is_category_slug_taken(db, "home-decor") is True
        assert await is_category_slug_taken(db, "HOME-DECOR") is True
        assert await is_category_slug_taken(db, "home-decor", exclude_category_id=cat_one.id) is False
        assert await is_category_slug_taken(db, "brand-new") is False

        assert await _find_unique_slug(db, "home-decor") == "home-decor-3"
        assert (
            await _find_unique_slug(db, "home-decor", exclude_category_id=cat_one.id)
            == "home-decor"
        )
        assert await generate_unique_category_slug(db, "  Home   Decor! ") == "home-decor-3"
        assert (
            await generate_unique_category_slug(
                db,
                "Home & Decor",
                exclude_category_id=cat_one.id,
            )
            == "home-decor"
        )
        assert await generate_unique_category_slug(db, "!!!") == "category-2"


@pytest.mark.asyncio
async def test_category_create_manual_and_auto_slug_rules(category_crud_env):
    session_factory, _ = category_crud_env
    actors = await _seed_users(session_factory)
    admin_headers = actors["admin_headers"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Custom explicit slug preserved and normalized
        custom = await client.post(
            "/admin/categories",
            json={"name": "Home Decor", "slug": "my-custom-category"},
            headers=admin_headers,
        )
        assert custom.status_code == 201
        assert custom.json()["slug"] == "my-custom-category"

        # Uppercase, spaces, and punctuation in custom slug are normalized
        normalized = await client.post(
            "/admin/categories",
            json={"name": "Artisan Textiles", "slug": "  MY Custom__Slug!  "},
            headers=admin_headers,
        )
        assert normalized.status_code == 201
        assert normalized.json()["slug"] == "my-custom-slug"

        # Auto-generated slug when omitted
        auto_one = await client.post(
            "/admin/categories",
            json={"name": "Brass Lamps"},
            headers=admin_headers,
        )
        assert auto_one.status_code == 201
        assert auto_one.json()["slug"] == "brass-lamps"

        # Automatic collision resolution adds numbered suffixes (-2, -3, ...)
        # Note: name is distinct while base slug ("brass-lamps") matches existing slug
        auto_two = await client.post(
            "/admin/categories",
            json={"name": "Brass   Lamps!"},
            headers=admin_headers,
        )
        assert auto_two.status_code == 201
        assert auto_two.json()["slug"] == "brass-lamps-2"

        auto_three = await client.post(
            "/admin/categories",
            json={"name": "Brass & Lamps?"},
            headers=admin_headers,
        )
        assert auto_three.status_code == 201
        assert auto_three.json()["slug"] == "brass-lamps-3"

        # Explicitly supplied duplicate slug returns HTTP 409 (after normalization)
        dup_explicit = await client.post(
            "/admin/categories",
            json={"name": "Different Category", "slug": "  MY-CUSTOM-CATEGORY  "},
            headers=admin_headers,
        )
        assert dup_explicit.status_code == 409

        # Case-insensitive duplicate name continues to return HTTP 409 even with unique custom slug
        dup_name = await client.post(
            "/admin/categories",
            json={"name": "home decor", "slug": "completely-different-slug"},
            headers=admin_headers,
        )
        assert dup_name.status_code == 409

        # Empty / whitespace / non-alphanumeric explicitly supplied slugs are rejected
        for invalid_slug in ("", "   ", "---", "!!!"):
            bad = await client.post(
                "/admin/categories",
                json={"name": f"Valid Name {invalid_slug!r}", "slug": invalid_slug},
                headers=admin_headers,
            )
            assert bad.status_code == 422


@pytest.mark.asyncio
async def test_category_update_two_mode_slug_regeneration_and_validation(category_crud_env):
    session_factory, _ = category_crud_env
    actors = await _seed_users(session_factory)
    admin_headers = actors["admin_headers"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        primary = (
            await client.post(
                "/admin/categories",
                json={"name": "Old Decor"},
                headers=admin_headers,
            )
        ).json()
        other = (
            await client.post(
                "/admin/categories",
                json={"name": "Other Category", "slug": "taken-slug"},
                headers=admin_headers,
            )
        ).json()
        taken_base = (
            await client.post(
                "/admin/categories",
                json={"name": "Reserved Target", "slug": "indian-sculptures"},
                headers=admin_headers,
            )
        ).json()
        assert taken_base["slug"] == "indian-sculptures"

        # Link a product to primary category to confirm product sync continues working
        linked_prod = await client.post(
            "/items/",
            json={
                "name": "Terracotta Wall Plate",
                "description": "Hand-painted plate",
                "price": 150.0,
                "stock": 6,
                "category_id": primary["id"],
            },
            headers=admin_headers,
        )
        assert linked_prod.status_code == 201
        prod_id = linked_prod.json()["id"]

        # 1. Update name only -> automatically regenerates slug and syncs linked products
        r_name_only = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"name": "Indian Wall Decor"},
            headers=admin_headers,
        )
        assert r_name_only.status_code == 200
        assert r_name_only.json()["name"] == "Indian Wall Decor"
        assert r_name_only.json()["slug"] == "indian-wall-decor"

        prod_after_rename = (await client.get(f"/items/{prod_id}")).json()
        assert prod_after_rename["category"] == "Indian Wall Decor"
        assert prod_after_rename["category_id"] == primary["id"]
        pub_prod = (await client.get(f"/public/products/{prod_id}")).json()
        assert pub_prod["category_details"]["slug"] == "indian-wall-decor"

        # 2. Update name when generated slug matches THIS category's own slug -> keeps slug without -2
        r_same_base = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"name": "Indian & Wall Decor!"},
            headers=admin_headers,
        )
        assert r_same_base.status_code == 200
        assert r_same_base.json()["slug"] == "indian-wall-decor"

        # 3. Update name AND explicit custom slug -> explicit slug takes precedence & is normalized
        r_name_and_custom = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"name": "Heritage Wall Art", "slug": "  Wall Art Special!  "},
            headers=admin_headers,
        )
        assert r_name_and_custom.status_code == 200
        assert r_name_and_custom.json()["name"] == "Heritage Wall Art"
        assert r_name_and_custom.json()["slug"] == "wall-art-special"
        assert (await client.get(f"/items/{prod_id}")).json()["category"] == "Heritage Wall Art"

        # 4. Update only slug -> keeps existing category name untouched
        r_slug_only = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"slug": "premium-wall-art"},
            headers=admin_headers,
        )
        assert r_slug_only.status_code == 200
        assert r_slug_only.json()["name"] == "Heritage Wall Art"
        assert r_slug_only.json()["slug"] == "premium-wall-art"
        assert (await client.get(f"/items/{prod_id}")).json()["category"] == "Heritage Wall Art"

        # 5. Update with category's own current slug -> succeeds without false 409 conflict
        r_self_slug = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"slug": "premium-wall-art"},
            headers=admin_headers,
        )
        assert r_self_slug.status_code == 200
        assert r_self_slug.json()["slug"] == "premium-wall-art"

        # 6. Update name only when generated slug is already taken by another category -> auto suffix -2
        r_name_collision = await client.patch(
            f"/admin/categories/{other['id']}",
            json={"name": "Indian Sculptures"},
            headers=admin_headers,
        )
        assert r_name_collision.status_code == 200
        assert r_name_collision.json()["name"] == "Indian Sculptures"
        assert r_name_collision.json()["slug"] == "indian-sculptures-2"

        # 7. Reject duplicate custom slug on update -> HTTP 409
        r_dup_slug = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"slug": "indian-sculptures-2"},
            headers=admin_headers,
        )
        assert r_dup_slug.status_code == 409

        # 8. Reject empty update payload -> HTTP 400
        r_empty = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={},
            headers=admin_headers,
        )
        assert r_empty.status_code == 400

        # 9. Reject explicit null name -> meaningful error, preserving stored values
        r_null_name = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"name": None},
            headers=admin_headers,
        )
        assert r_null_name.status_code == 400
        assert "null" in r_null_name.json()["detail"].lower()

        # 10. Reject explicit null slug (even alongside name!) -> must NOT treat null slug as omitted
        r_null_slug_only = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"slug": None},
            headers=admin_headers,
        )
        assert r_null_slug_only.status_code == 400
        assert "null" in r_null_slug_only.json()["detail"].lower()

        r_name_with_null_slug = await client.patch(
            f"/admin/categories/{primary['id']}",
            json={"name": "Should Not Apply", "slug": None},
            headers=admin_headers,
        )
        assert r_name_with_null_slug.status_code == 400
        assert "null" in r_name_with_null_slug.json()["detail"].lower()

        # 11. Reject invalid blank/non-alphanumeric name or slug on update -> 422
        assert (
            await client.patch(
                f"/admin/categories/{primary['id']}",
                json={"name": "   "},
                headers=admin_headers,
            )
        ).status_code == 422
        assert (
            await client.patch(
                f"/admin/categories/{primary['id']}",
                json={"slug": "   "},
                headers=admin_headers,
            )
        ).status_code == 422

        # Confirm failed requests preserved stored category values
        final_cat = (
            await client.get(f"/admin/categories/{primary['id']}", headers=admin_headers)
        ).json()
        assert final_cat["name"] == "Heritage Wall Art"
        assert final_cat["slug"] == "premium-wall-art"


def test_category_openapi_schema_slug_optional_and_examples():
    schema = app.openapi()
    components = schema["components"]["schemas"]

    create_schema = components["CategoryCreate"]
    assert create_schema.get("required") == ["name"]
    assert "slug" not in create_schema.get("required", [])
    assert "optional" in create_schema["properties"]["slug"]["description"].lower()
    assert create_schema.get("example") == {"name": "Home Decor"}

    update_schema = components["CategoryUpdate"]
    assert update_schema.get("required", []) == []

    post_examples = schema["paths"]["/admin/categories"]["post"]["requestBody"]["content"][
        "application/json"
    ]["examples"]
    assert post_examples["auto_slug"]["value"] == {"name": "Home Decor"}
    assert post_examples["custom_slug"]["value"] == {
        "name": "Home Decor",
        "slug": "my-custom-category",
    }

    patch_examples = schema["paths"]["/admin/categories/{category_id}"]["patch"]["requestBody"][
        "content"
    ]["application/json"]["examples"]
    assert patch_examples["update_name_auto_slug"]["value"] == {"name": "Indian Wall Decor"}
    assert patch_examples["update_name_custom_slug"]["value"] == {
        "name": "Indian Wall Decor",
        "slug": "wall-art-special",
    }
    assert patch_examples["update_slug_only"]["value"] == {"slug": "premium-wall-art"}


@pytest.mark.asyncio
async def test_category_integrity_error_rollback_and_auto_slug_retry(
    category_crud_env,
    monkeypatch,
):
    from src.routers import admin as admin_router
    from src.services import category_service

    session_factory, _ = category_crud_env
    actors = await _seed_users(session_factory)
    admin_headers = actors["admin_headers"]

    async with session_factory() as db:
        existing = Category(name="Existing Taken", slug="race-slug")
        editable = Category(name="Initial Cat", slug="initial-cat")
        db.add_all([existing, editable])
        await db.commit()
        await db.refresh(editable)
        editable_id = editable.id

        prod = Item(
            name="Race Craft",
            description="Craft item",
            price=200.0,
            stock=3,
            category="Initial Cat",
            category_id=editable_id,
        )
        db.add(prod)
        await db.commit()
        await db.refresh(prod)
        prod_id = prod.id

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Auto-slug IntegrityError race rolls back cleanly and retries to "-2"
        create_calls = {"count": 0}
        real_resolve_create = category_service.resolve_category_slug_for_create

        async def flaky_create(db_arg, *, name, custom_slug):
            create_calls["count"] += 1
            if create_calls["count"] == 1 and custom_slug is None:
                return "race-slug", False
            return await real_resolve_create(db_arg, name=name, custom_slug=custom_slug)

        monkeypatch.setattr(admin_router, "resolve_category_slug_for_create", flaky_create)
        auto_race_resp = await client.post(
            "/admin/categories",
            json={"name": "Race Slug"},
            headers=admin_headers,
        )
        assert auto_race_resp.status_code == 201
        assert auto_race_resp.json()["slug"] == "race-slug-2"
        assert create_calls["count"] == 2

        # 2. Manual slug IntegrityError race does NOT auto-rename; rolls back and returns 409
        async def bypass_precheck_manual(db_arg, *, name, custom_slug):
            return custom_slug, True

        monkeypatch.setattr(admin_router, "resolve_category_slug_for_create", bypass_precheck_manual)
        manual_race_resp = await client.post(
            "/admin/categories",
            json={"name": "Manual Race Cat", "slug": "race-slug"},
            headers=admin_headers,
        )
        assert manual_race_resp.status_code == 409

        # 3. Update name-only IntegrityError race rolls back item+category transaction and retries to "-2"
        update_calls = {"count": 0}
        real_resolve_update = category_service.resolve_category_slug_for_update

        async def flaky_update(
            db_arg,
            *,
            category_id,
            name_updated,
            new_name,
            slug_supplied,
            supplied_slug,
        ):
            update_calls["count"] += 1
            if update_calls["count"] == 1 and not slug_supplied:
                return "race-slug", False
            return await real_resolve_update(
                db_arg,
                category_id=category_id,
                name_updated=name_updated,
                new_name=new_name,
                slug_supplied=slug_supplied,
                supplied_slug=supplied_slug,
            )

        monkeypatch.setattr(admin_router, "resolve_category_slug_for_update", flaky_update)
        upd_race_resp = await client.patch(
            f"/admin/categories/{editable_id}",
            json={"name": "Race Slug!"},
            headers=admin_headers,
        )
        assert upd_race_resp.status_code == 200
        assert upd_race_resp.json()["name"] == "Race Slug!"
        assert upd_race_resp.json()["slug"] == "race-slug-3"
        assert update_calls["count"] == 2

        item_after = (await client.get(f"/items/{prod_id}")).json()
        assert item_after["category"] == "Race Slug!"
        assert item_after["category_id"] == editable_id
