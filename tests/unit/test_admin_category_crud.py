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

        # 1. Create product by category name -> links to Clothing
        prod_a = await client.post(
            "/items/",
            json={
                "name": "Kurta",
                "description": "Silk kurta",
                "price": 100.0,
                "stock": 5,
                "category": "clothing",
            },
            headers=admin_headers,
        )
        assert prod_a.status_code == 201
        assert prod_a.json()["category_id"] == cat_a["id"]
        assert prod_a.json()["category"] == "Clothing"

        # 2. Create product by category_id only -> resolves Clothing name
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

        # 3. Conflicting category name + category_id rejected with 400
        bad_prod = await client.post(
            "/items/",
            json={
                "name": "Conflict Item",
                "description": "Should fail",
                "price": 10.0,
                "stock": 2,
                "category": "Ceramics",
                "category_id": cat_a["id"],
            },
            headers=admin_headers,
        )
        assert bad_prod.status_code == 400

        # Consistent category name + category_id succeeds
        prod_c = await client.post(
            "/items/",
            json={
                "name": "Clay Mug",
                "description": "Stoneware mug",
                "price": 30.0,
                "stock": 4,
                "category": "Ceramics",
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

        # 5. Renaming Clothing -> Fashion updates ALL linked products' category strings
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
        assert got_b["category_id"] == cat_a["id"]
        assert got_b["category"] == "Fashion"

        # Cart continues working with renamed category
        cart_items = (await client.get("/cart/", headers=buyer_headers)).json()
        assert len(cart_items) == 1 and cart_items[0]["item_id"] == prod_a.json()["id"]

        # 6. Conflicting PUT /items/{id} rejected with 400
        bad_upd = await client.put(
            f"/items/{prod_a.json()['id']}",
            json={"category": "Ceramics", "category_id": cat_a["id"]},
            headers=admin_headers,
        )
        assert bad_upd.status_code == 400

        # Reassign prod_a and clear prod_b category -> then delete Fashion category cleanly
        assert (
            await client.put(
                f"/items/{prod_a.json()['id']}",
                json={"category_id": cat_b["id"]},
                headers=admin_headers,
            )
        ).json()["category"] == "Ceramics"

        cleared_b = await client.put(
            f"/items/{prod_b.json()['id']}",
            json={"category": ""},
            headers=admin_headers,
        )
        assert cleared_b.status_code == 200
        assert cleared_b.json()["category"] is None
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
