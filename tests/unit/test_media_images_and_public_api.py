import io
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import Category, CategoryImage, Item, ProductImage, User


def _make_raster_bytes(fmt: str = "PNG", color: tuple[int, int, int] = (20, 120, 200), size: tuple[int, int] = (32, 32)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest_asyncio.fixture
async def media_test_env(tmp_path, monkeypatch):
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
        yield session_factory, media_dir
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
        regular = User(
            email="buyer@example.com",
            hashed_password=hash_password("buyerpass"),
            Name="Buyer",
            Phone_Number="9876543210",
            is_admin=False,
        )
        cat_one = Category(name="Wall Art", slug="wall-art")
        cat_two = Category(name="Sculptures", slug="sculptures")
        db.add_all([admin, regular, cat_one, cat_two])
        await db.flush()

        prod_one = Item(
            name="Sunset Canvas",
            description="Acrylic painting",
            price=149.99,
            stock=7,
            category="Wall Art",
            category_id=cat_one.id,
            image="https://legacy.example/fallback-sunset.jpg",
            is_featured=True,
        )
        prod_two = Item(
            name="Bronze Owl",
            description="Cast sculpture",
            price=249.50,
            stock=3,
            category="Sculptures",
            category_id=cat_two.id,
            image="https://legacy.example/fallback-owl.jpg",
            is_featured=False,
        )
        db.add_all([prod_one, prod_two])
        await db.commit()
        await db.refresh(cat_one)
        await db.refresh(cat_two)
        await db.refresh(prod_one)
        await db.refresh(prod_two)

    admin_token = create_access_token({"email": "admin@example.com", "is_admin": True})
    user_token = create_access_token({"email": "buyer@example.com", "is_admin": False})
    return {
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
        "user_headers": {"Authorization": f"Bearer {user_token}"},
        "cat_one": cat_one,
        "cat_two": cat_two,
        "prod_one": prod_one,
        "prod_two": prod_two,
    }


@pytest.mark.asyncio
async def test_admin_product_image_crud_and_primary_rules(media_test_env):
    session_factory, media_dir = media_test_env
    ctx = await _seed_actors_and_catalog(session_factory)
    prod_one = ctx["prod_one"]
    prod_two = ctx["prod_two"]
    admin_headers = ctx["admin_headers"]

    png_bytes = _make_raster_bytes("PNG", (255, 0, 0))
    webp_bytes = _make_raster_bytes("WEBP", (0, 255, 0))
    jpeg_bytes = _make_raster_bytes("JPEG", (0, 0, 255))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # First upload auto-becomes primary even if is_primary=false
        up1 = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("../../evil/first.png", png_bytes, "image/png")},
            data={"is_primary": "false", "sort_order": "2"},
            headers=admin_headers,
        )
        assert up1.status_code == 201
        img1 = up1.json()
        assert img1["product_id"] == prod_one.id
        assert img1["is_primary"] is True
        assert img1["original_filename"] == "first.png"
        assert img1["content_type"] == "image/png"
        assert img1["image_url"].startswith("http://test/media/products/")
        assert "storage_key" not in img1
        assert str(media_dir) not in img1["image_url"]

        # Second upload explicitly primary demotes first
        up2 = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("second.webp", webp_bytes, "image/webp")},
            data={"is_primary": "true", "sort_order": "1"},
            headers=admin_headers,
        )
        assert up2.status_code == 201
        img2 = up2.json()
        assert img2["is_primary"] is True

        # List ordered primary-first
        listed = await client.get(
            f"/admin/products/{prod_one.id}/images",
            headers=admin_headers,
        )
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()] == [img2["id"], img1["id"]]
        assert listed.json()[0]["is_primary"] is True
        assert listed.json()[1]["is_primary"] is False

        # Cross-product ownership blocked with 404
        assert (
            await client.put(
                f"/admin/products/{prod_two.id}/images/{img2['id']}",
                data={"sort_order": "5"},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.delete(
                f"/admin/products/{prod_two.id}/images/{img2['id']}",
                headers=admin_headers,
            )
        ).status_code == 404

        # Replace img2 with JPEG
        old_filename = img2["image_url"].rsplit("/", 1)[-1]
        assert (media_dir / "products" / old_filename).exists()

        rep = await client.put(
            f"/admin/products/{prod_one.id}/images/{img2['id']}",
            files={"file": ("replaced.jpg", jpeg_bytes, "image/jpeg")},
            data={"sort_order": "0"},
            headers=admin_headers,
        )
        assert rep.status_code == 200
        rep_body = rep.json()
        assert rep_body["content_type"] == "image/jpeg"
        assert rep_body["sort_order"] == 0
        assert rep_body["is_primary"] is True
        new_filename = rep_body["image_url"].rsplit("/", 1)[-1]
        assert (media_dir / "products" / new_filename).exists()
        assert not (media_dir / "products" / old_filename).exists()

        # Public URL returns real image bytes without auth
        fetched = await client.get(f"/media/products/{new_filename}")
        assert fetched.status_code == 200
        assert fetched.content == jpeg_bytes

        # Delete primary img2 -> img1 promoted to primary and file removed
        delete_resp = await client.delete(
            f"/admin/products/{prod_one.id}/images/{img2['id']}",
            headers=admin_headers,
        )
        assert delete_resp.status_code == 204
        assert not (media_dir / "products" / new_filename).exists()

        listed_after = await client.get(
            f"/admin/products/{prod_one.id}/images",
            headers=admin_headers,
        )
        assert len(listed_after.json()) == 1
        assert listed_after.json()[0]["id"] == img1["id"]
        assert listed_after.json()[0]["is_primary"] is True

    # Confirm DB matches
    async with session_factory() as db:
        rows = (
            await db.execute(select(ProductImage).where(ProductImage.product_id == prod_one.id))
        ).scalars().all()
        assert len(rows) == 1
        assert rows[0].id == img1["id"]
        assert rows[0].is_primary is True


@pytest.mark.asyncio
async def test_admin_category_image_crud_and_listing(media_test_env):
    session_factory, media_dir = media_test_env
    ctx = await _seed_actors_and_catalog(session_factory)
    cat_one = ctx["cat_one"]
    cat_two = ctx["cat_two"]
    admin_headers = ctx["admin_headers"]

    png_bytes = _make_raster_bytes("PNG", (50, 50, 50))
    webp_bytes = _make_raster_bytes("WEBP", (200, 150, 10))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        cats_resp = await client.get("/admin/categories", headers=admin_headers)
        assert cats_resp.status_code == 200
        assert {c["name"] for c in cats_resp.json()} == {"Wall Art", "Sculptures"}

        up1 = await client.post(
            f"/admin/categories/{cat_one.id}/images",
            files={"file": ("cat1.png", png_bytes, "image/png")},
            headers=admin_headers,
        )
        up2 = await client.post(
            f"/admin/categories/{cat_one.id}/images",
            files={"file": ("cat2.webp", webp_bytes, "image/webp")},
            data={"is_primary": "true", "sort_order": "1"},
            headers=admin_headers,
        )
        assert up1.status_code == 201
        assert up2.status_code == 201
        img1 = up1.json()
        img2 = up2.json()

        # Ownership enforcement across categories
        assert (
            await client.put(
                f"/admin/categories/{cat_two.id}/images/{img2['id']}",
                data={"sort_order": "3"},
                headers=admin_headers,
            )
        ).status_code == 404
        assert (
            await client.delete(
                f"/admin/categories/{cat_two.id}/images/{img2['id']}",
                headers=admin_headers,
            )
        ).status_code == 404

        listed = await client.get(
            f"/admin/categories/{cat_one.id}/images",
            headers=admin_headers,
        )
        assert listed.status_code == 200
        assert [i["id"] for i in listed.json()] == [img2["id"], img1["id"]]

        # Replace img1 preserves img2
        new_png = _make_raster_bytes("PNG", (12, 34, 56))
        rep = await client.put(
            f"/admin/categories/{cat_one.id}/images/{img1['id']}",
            files={"file": ("cat1-new.png", new_png, "image/png")},
            headers=admin_headers,
        )
        assert rep.status_code == 200
        cat2_file = img2["image_url"].rsplit("/", 1)[-1]
        assert (media_dir / "categories" / cat2_file).exists()

        # Delete img2 promotes img1 and cleans up img2 file
        del_resp = await client.delete(
            f"/admin/categories/{cat_one.id}/images/{img2['id']}",
            headers=admin_headers,
        )
        assert del_resp.status_code == 204
        assert not (media_dir / "categories" / cat2_file).exists()

        after = await client.get(
            f"/admin/categories/{cat_one.id}/images",
            headers=admin_headers,
        )
        assert len(after.json()) == 1
        assert after.json()[0]["is_primary"] is True


@pytest.mark.asyncio
async def test_image_validation_auth_and_failure_safety(media_test_env, monkeypatch):
    session_factory, media_dir = media_test_env
    ctx = await _seed_actors_and_catalog(session_factory)
    prod_one = ctx["prod_one"]
    cat_one = ctx["cat_one"]
    admin_headers = ctx["admin_headers"]
    user_headers = ctx["user_headers"]

    valid_png = _make_raster_bytes("PNG")
    gif_bytes = _make_raster_bytes("GIF")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Unauthenticated and non-admin rejected
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("a.png", valid_png, "image/png")},
            )
        ).status_code in (401, 403)
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("a.png", valid_png, "image/png")},
                headers=user_headers,
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/admin/categories/{cat_one.id}/images",
                files={"file": ("a.png", valid_png, "image/png")},
                headers=user_headers,
            )
        ).status_code == 403

        # Unsupported formats rejected (SVG, HTML, GIF, corrupt bytes, empty)
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/svg+xml")},
                headers=admin_headers,
            )
        ).status_code == 415
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("page.html", b"<html><script>alert(1)</script></html>", "text/html")},
                headers=admin_headers,
            )
        ).status_code == 415
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("anim.gif", gif_bytes, "image/png")},
                headers=admin_headers,
            )
        ).status_code == 415
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("broken.jpg", b"not-a-real-jpeg", "image/jpeg")},
                headers=admin_headers,
            )
        ).status_code == 400
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("empty.png", b"", "image/png")},
                headers=admin_headers,
            )
        ).status_code == 400

        # Oversized upload rejected with 413
        monkeypatch.setenv("MAX_IMAGE_UPLOAD_BYTES", "100")
        assert (
            await client.post(
                f"/admin/products/{prod_one.id}/images",
                files={"file": ("big.png", valid_png, "image/png")},
                headers=admin_headers,
            )
        ).status_code == 413
        assert (
            await client.post(
                f"/admin/categories/{cat_one.id}/images",
                files={"file": ("big.png", valid_png, "image/png")},
                headers=admin_headers,
            )
        ).status_code == 413
        monkeypatch.setenv("MAX_IMAGE_UPLOAD_BYTES", str(5 * 1024 * 1024))

        # Upload valid image, then fail replacement with invalid SVG -> old file preserved!
        up = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("good.png", valid_png, "image/png")},
            headers=admin_headers,
        )
        assert up.status_code == 201
        img_id = up.json()["id"]
        saved_name = up.json()["image_url"].rsplit("/", 1)[-1]
        assert (media_dir / "products" / saved_name).exists()

        bad_rep = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_id}",
            files={"file": ("evil.svg", b"<svg></svg>", "image/svg+xml")},
            headers=admin_headers,
        )
        assert bad_rep.status_code == 415
        assert (media_dir / "products" / saved_name).exists()

    # DB failure during upload cleans up new file without leaving orphan
    async def failing_get_db():
        async with session_factory() as session:
            session.commit = AsyncMock(side_effect=SQLAlchemyError("simulated commit failure"))
            yield session

    app.dependency_overrides[get_db] = failing_get_db
    files_before = set((media_dir / "products").iterdir())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        fail_up = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("orphan-test.png", valid_png, "image/png")},
            headers=admin_headers,
        )
    assert fail_up.status_code == 500
    assert set((media_dir / "products").iterdir()) == files_before


@pytest.mark.asyncio
async def test_public_endpoints_legacy_fallback_and_product_delete_cleanup(media_test_env):
    session_factory, media_dir = media_test_env
    ctx = await _seed_actors_and_catalog(session_factory)
    cat_one = ctx["cat_one"]
    prod_one = ctx["prod_one"]
    prod_two = ctx["prod_two"]
    admin_headers = ctx["admin_headers"]

    png_bytes = _make_raster_bytes("PNG")
    webp_bytes = _make_raster_bytes("WEBP")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Upload image to prod_one and cat_one; leave prod_two with legacy Item.image only
        up_prod = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("sunset.png", png_bytes, "image/png")},
            headers=admin_headers,
        )
        up_cat = await client.post(
            f"/admin/categories/{cat_one.id}/images",
            files={"file": ("wallart.webp", webp_bytes, "image/webp")},
            headers=admin_headers,
        )
        assert up_prod.status_code == 201
        assert up_cat.status_code == 201
        prod_img_url = up_prod.json()["image_url"]
        cat_img_url = up_cat.json()["image_url"]

        # Public products list without auth
        pub_prods = await client.get("/public/products")
        assert pub_prods.status_code == 200
        by_id = {p["id"]: p for p in pub_prods.json()}
        assert "stock" not in by_id[prod_one.id]
        assert "storage_key" not in str(pub_prods.json())
        assert by_id[prod_one.id]["category_id"] == cat_one.id
        assert by_id[prod_one.id]["category_details"]["name"] == "Wall Art"
        assert by_id[prod_one.id]["primary_image_url"] == prod_img_url
        assert by_id[prod_one.id]["image"] == prod_img_url
        # Legacy fallback when no uploaded image exists
        assert by_id[prod_two.id]["primary_image_url"] == "https://legacy.example/fallback-owl.jpg"
        assert by_id[prod_two.id]["image"] == "https://legacy.example/fallback-owl.jpg"
        assert by_id[prod_two.id]["images"] == []

        # Public product detail & product images
        pub_detail = await client.get(f"/public/products/{prod_one.id}")
        assert pub_detail.status_code == 200
        assert pub_detail.json()["primary_image_url"] == prod_img_url

        pub_prod_imgs = await client.get(f"/public/products/{prod_one.id}/images")
        assert pub_prod_imgs.status_code == 200
        assert len(pub_prod_imgs.json()) == 1
        assert pub_prod_imgs.json()[0]["image_url"] == prod_img_url

        # Public categories list, detail & images
        pub_cats = await client.get("/public/categories")
        assert pub_cats.status_code == 200
        wall_art = next(c for c in pub_cats.json() if c["id"] == cat_one.id)
        assert wall_art["primary_image_url"] == cat_img_url
        assert [p["id"] for p in wall_art["products"]] == [prod_one.id]
        assert "stock" not in wall_art["products"][0]

        pub_cat_detail = await client.get(f"/public/categories/{cat_one.id}")
        assert pub_cat_detail.status_code == 200
        assert [p["id"] for p in pub_cat_detail.json()["products"]] == [prod_one.id]

        pub_cat_imgs = await client.get(f"/public/categories/{cat_one.id}/images")
        assert pub_cat_imgs.status_code == 200
        assert pub_cat_imgs.json()[0]["image_url"] == cat_img_url

        # Static media fetches & traversal safety
        assert (await client.get(prod_img_url)).content == png_bytes
        assert (await client.get(cat_img_url)).content == webp_bytes
        assert (await client.get("/media/../requirements.txt")).status_code in (400, 404)

        # Missing product / category return 404
        assert (await client.get("/public/products/999999")).status_code == 404
        assert (await client.get("/public/products/999999/images")).status_code == 404
        assert (await client.get("/public/categories/999999")).status_code == 404
        assert (await client.get("/public/categories/999999/images")).status_code == 404

        # Deleting a product cleans up its uploaded product image files
        prod_filename = prod_img_url.rsplit("/", 1)[-1]
        assert (media_dir / "products" / prod_filename).exists()
        del_item = await client.delete(f"/items/{prod_one.id}", headers=admin_headers)
        assert del_item.status_code == 204
        assert not (media_dir / "products" / prod_filename).exists()
        assert (await client.get(prod_img_url)).status_code == 404

        # Category image persists independently when a product is deleted
        cat_filename = cat_img_url.rsplit("/", 1)[-1]
        assert (media_dir / "categories" / cat_filename).exists()
        assert (await client.get(cat_img_url)).status_code == 200


def test_swagger_openapi_image_upload_and_replace_binary_file_controls():
    app.openapi_schema = None
    schema = app.openapi()
    components = schema["components"]["schemas"]

    for path, expect_file_required in (
        ("/admin/products/{product_id}/images", True),
        ("/admin/products/{product_id}/images/{image_id}", False),
        ("/admin/categories/{category_id}/images", True),
        ("/admin/categories/{category_id}/images/{image_id}", False),
    ):
        method = "post" if expect_file_required else "put"
        req_body = schema["paths"][path][method]["requestBody"]
        assert list(req_body["content"].keys()) == ["multipart/form-data"]

        multipart_schema = req_body["content"]["multipart/form-data"]["schema"]
        assert "allOf" not in multipart_schema
        ref = multipart_schema["$ref"]
        comp_name = ref.rsplit("/", 1)[-1]
        comp = components[comp_name]
        props = comp["properties"]

        assert props["file"]["type"] == "string"
        assert props["file"]["format"] == "binary"
        assert "anyOf" not in props["file"]

        assert props["is_primary"]["type"] == "boolean"
        assert "anyOf" not in props["is_primary"]
        assert props["sort_order"]["type"] == "integer"
        assert "anyOf" not in props["sort_order"]

        required = set(comp.get("required", []))
        if expect_file_required:
            assert "file" in required
        else:
            assert "file" not in required
            assert req_body.get("required") is not True
        assert "is_primary" not in required
        assert "sort_order" not in required


@pytest.mark.asyncio
async def test_replace_product_image_all_combinations_and_failure_preservation(media_test_env):
    session_factory, media_dir = media_test_env
    ctx = await _seed_actors_and_catalog(session_factory)
    prod_one = ctx["prod_one"]
    admin_headers = ctx["admin_headers"]

    png_a = _make_raster_bytes("PNG", (220, 20, 20))
    webp_b = _make_raster_bytes("WEBP", (20, 220, 20))
    jpeg_a2 = _make_raster_bytes("JPEG", (20, 20, 220))
    png_b2 = _make_raster_bytes("PNG", (180, 180, 20))
    webp_b3 = _make_raster_bytes("WEBP", (20, 180, 180))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        up_a = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("a.png", png_a, "image/png")},
            data={"sort_order": "0"},
            headers=admin_headers,
        )
        up_b = await client.post(
            f"/admin/products/{prod_one.id}/images",
            files={"file": ("b.webp", webp_b, "image/webp")},
            data={"is_primary": "false", "sort_order": "1"},
            headers=admin_headers,
        )
        assert up_a.status_code == 201 and up_b.status_code == 201
        img_a = up_a.json()
        img_b = up_b.json()

        # A. Replace image file only -> keeps is_primary and sort_order
        old_b_file = media_dir / "products" / img_b["image_url"].rsplit("/", 1)[-1]
        rep_file_only = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            files={"file": ("b2.png", png_b2, "image/png")},
            headers=admin_headers,
        )
        assert rep_file_only.status_code == 200
        body_a = rep_file_only.json()
        assert body_a["is_primary"] is False
        assert body_a["sort_order"] == 1
        assert body_a["content_type"] == "image/png"
        b2_file = media_dir / "products" / body_a["image_url"].rsplit("/", 1)[-1]
        assert b2_file.exists() and not old_b_file.exists()

        # B. Change primary status only (no file) -> promotes img_b, preserves file
        rep_primary_only = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            data={"is_primary": "true"},
            headers=admin_headers,
        )
        assert rep_primary_only.status_code == 200
        assert rep_primary_only.json()["is_primary"] is True
        assert rep_primary_only.json()["image_url"] == body_a["image_url"]
        assert b2_file.exists()

        # C. Change sort order only (no file)
        rep_sort_only = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            data={"sort_order": "2"},
            headers=admin_headers,
        )
        assert rep_sort_only.status_code == 200
        assert rep_sort_only.json()["sort_order"] == 2
        assert rep_sort_only.json()["is_primary"] is True
        assert b2_file.exists()

        # D. Replace file and update primary status together
        old_a_file = media_dir / "products" / img_a["image_url"].rsplit("/", 1)[-1]
        rep_file_primary = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_a['id']}",
            files={"file": ("a2.jpg", jpeg_a2, "image/jpeg")},
            data={"is_primary": "true"},
            headers=admin_headers,
        )
        assert rep_file_primary.status_code == 200
        body_d = rep_file_primary.json()
        assert body_d["is_primary"] is True
        assert body_d["content_type"] == "image/jpeg"
        a2_file = media_dir / "products" / body_d["image_url"].rsplit("/", 1)[-1]
        assert a2_file.exists() and not old_a_file.exists()

        # E. Replace file and update sort_order together
        rep_file_sort = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            files={"file": ("b3.webp", webp_b3, "image/webp")},
            data={"sort_order": "5"},
            headers=admin_headers,
        )
        assert rep_file_sort.status_code == 200
        body_e = rep_file_sort.json()
        assert body_e["sort_order"] == 5
        assert body_e["content_type"] == "image/webp"
        b3_file = media_dir / "products" / body_e["image_url"].rsplit("/", 1)[-1]
        assert b3_file.exists() and not b2_file.exists()

        # F. Update both metadata fields without uploading a file
        rep_meta_only = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            data={"is_primary": "true", "sort_order": "0"},
            headers=admin_headers,
        )
        assert rep_meta_only.status_code == 200
        assert rep_meta_only.json()["is_primary"] is True
        assert rep_meta_only.json()["sort_order"] == 0
        assert b3_file.exists()

        # Invalid file format rejected and existing file preserved
        invalid_rep = await client.put(
            f"/admin/products/{prod_one.id}/images/{img_b['id']}",
            files={"file": ("bad.svg", b"<svg></svg>", "image/svg+xml")},
            headers=admin_headers,
        )
        assert invalid_rep.status_code == 415
        assert b3_file.exists()
