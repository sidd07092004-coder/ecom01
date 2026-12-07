# jugnu-arts-backend



## Repository

`http://gitlab.internal-aumble.com/customer/creating-decore/jugnu-arts-backend.git`

## Run locally with Docker Compose

Create a `.env` file containing the required PostgreSQL and JWT settings, then run:

```sh
docker compose up --build
```

Swagger UI is available locally at `http://127.0.0.1:5004/docs`. For direct production access, use `http://<SERVER_IP>:5004/docs`. The container listens on port `4001`.

Set `CORS_ORIGINS` in `.env` as a comma-separated list of allowed browser origins. The checked-in `.env.example` preserves the current origin list. Docker Compose passes `.env` values into the backend container.

## PostgreSQL provisioning

An authorized PostgreSQL administrator must provision the dedicated `jugnuarts` database and `jugnuartsadmin` role before deploying the backend. Connect to the `postgres` maintenance database as the DBA and execute [`scripts/provision_postgres.sql`](./scripts/provision_postgres.sql) only after confirming neither resource already exists. The script creates a non-superuser role without `CREATEDB` and creates the database owned by that role. Then set the role password interactively in psql with `\password jugnuartsadmin`; the password is not stored in this repository. The application never creates roles or databases. If an administrator temporarily grants `CREATEDB`, revoke it after provisioning with `ALTER ROLE jugnuartsadmin NOCREATEDB`.

Set `DATABASE_URL` in the untracked local `.env` for development or in GitLab project **Settings > CI/CD > Variables** for deployment. In GitLab, mark it **Protected** and **Masked**. The URL must use the `postgresql+asyncpg` driver and the dedicated `jugnuarts` database. Never commit a real `.env` or put credentials in `alembic.ini`.

The container startup sequence is: wait for PostgreSQL, apply Alembic migrations, seed the configured administrator, then start Uvicorn. The deployment job performs a `SELECT 1` connectivity check before container replacement. Seeding is idempotent and never resets or promotes existing accounts.

### Automatic admin seeding

Set these variables in the untracked local `.env`:

```text
ADMIN_SEED_EMAIL=admin@example.com
ADMIN_SEED_PASSWORD=<local-test-password>
ADMIN_SEED_NAME=Administrator
```

For local Docker Compose, `.env.example` documents the local test configuration; use `docker compose up --build` to start PostgreSQL, migrations, seeding, and Swagger together. Swagger is available at `http://127.0.0.1:5004/docs`.

For production, configure protected and masked GitLab CI/CD variables for `DATABASE_URL`, `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ADMIN_SEED_EMAIL`, `ADMIN_SEED_PASSWORD`, `ADMIN_SEED_NAME`, and `CORS_ORIGINS`. Deployment validates all required variables, checks PostgreSQL connectivity, and runs a one-shot preflight via `scripts/entrypoint.sh` (`alembic upgrade head` + `python -m scripts.seed_admin` without starting Uvicorn) before stopping/renaming the existing container. Do not set `admin123` or any production credential as a fallback. If the new container fails `/docs` health verification, the deployment job automatically restores the previous container.

The seeder:

- creates the configured admin whenever that email does not exist, even if other admins already exist;
- preserves an existing admin and existing password;
- reports a conflict without promoting a non-admin whose email matches;
- verifies the stored password hash;
- safely serializes concurrent PostgreSQL seed runs.

To verify the local database directly:

```sh
docker exec jugnu-arts-postgres-local psql -U jugnuartsadmin -d jugnuarts \
  -c 'SELECT id, email, "is_admin", "Phone_Number" FROM users WHERE lower(email) = lower('\''admin@example.com'\'');'
```

Do not place plaintext passwords in SQL or logs. The login endpoint remains `POST /auth/login`; invalid credentials continue to return `400 Incorrect email or password`.

### Running PostgreSQL Concurrency Integration Tests Safely

`tests/integration/test_postgres_concurrency.py` resets its target database schema (`DROP SCHEMA public CASCADE`) before running Alembic migrations and real PostgreSQL `FOR UPDATE` row-locking tests. Safety guards refuse execution unless **both** `TEST_POSTGRES_URL` points to an explicitly named test database (such as `*_test`, never `jugnuarts` or any production/live name) **and** `JUGNU_ALLOW_TEST_DB_RESET=1` is set. It never falls back to `DATABASE_URL`.

Run against a dedicated disposable PostgreSQL container:

```sh
docker run -d --rm --name jugnu-concurrency-test-pg \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=testpass \
  -e POSTGRES_DB=jugnu_test \
  -p 127.0.0.1:15432:5432 \
  postgres:16-alpine

TEST_POSTGRES_URL="postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnu_test" \
  JUGNU_ALLOW_TEST_DB_RESET=1 \
  pytest tests/integration/test_postgres_concurrency.py -v

docker rm -f jugnu-concurrency-test-pg
```

### Authentication Profile, Logout Revocation, and Cart Updates

- **`GET /auth/profile/me`**: Returns the authenticated user's safe profile (`id`, `email`, `Name`, `Phone_Number`, `is_admin`, `created_at`, and nested `Address: {"line1", "city", "state", "zip"}`) mapped from existing `users` columns (`Address`, `City`, `State`, `Zip`) via `get_current_user`, excluding `hashed_password` and tokens.
- **`GET /auth/address` & `PATCH /auth/address`**: `GET /auth/address` preserves the legacy flat shape (`Address`, `City`, `State`, `Zip`). `PATCH /auth/address` accepts both the nested format (`{"Address": {"line1", "city", "state", "zip"}}`) and the legacy flat format (`{"Address", "City", "State", "Zip"}`), rejecting mixed conflicting formats.
- **`POST /auth/logout` (`jti` revocation)**: Access tokens include a unique `jti` claim. Calling `POST /auth/logout` revokes only the supplied token by storing its `jti`, `user_id`, and `expires_at` in `revoked_tokens` (and performs bounded cleanup of expired revocation records). Other active tokens for the same user remain valid.
  - **One-time deployment note**: Legacy JWTs issued before `jti` tracking do not contain a `jti` claim and are rejected with `401` once deployed; existing users must log in again once.
- **`PUT /cart/{item_id}`**: Validates stock and quantity (`> 0`), updates the user's cart item, and returns `CartItemInDB` with flattened product metadata (`id`, `item_id`, `quantity`, `name`, `category`, `price`, `image`).

### Categories, Persistent Image Storage, and Public Media APIs

#### Database Tables & Relationships

- **`categories`**: Stores normalized categories (`id`, `name`, `slug`, `created_at`, `updated_at`) with case-insensitive uniqueness on `lower(name)` and unique `slug`.
- **`items.category_id`**: Foreign key (`ON DELETE SET NULL`) referencing `categories.id` (one Category -> many Products) and the authoritative source of truth for product categories across all GET, search, public, and cart APIs. Creating or updating items via `/items/` accepts `category_id` only (`category` and `image` fields are forbidden on create/update requests). Migration `h6c7d8e9f0a1` deterministically backfilled existing rows while preserving legacy compatibility columns.
- **`product_images`** (`items.id` FK, `ON DELETE CASCADE`) and **`category_images`** (`categories.id` FK, `ON DELETE CASCADE`): Store metadata (`storage_key`, `original_filename`, `content_type`, `size_bytes`, `is_primary`, `sort_order`, `created_at`, `updated_at`) with partial unique indexes ensuring at most one primary image per product or category.

#### Persistent Storage & Environment Variables

- `MEDIA_ROOT=/app/media`: Filesystem directory storing binary image files under `/app/media/products/` and `/app/media/categories/` using UUID filenames and atomic writes (raw image bytes are never stored in PostgreSQL).
- `MEDIA_BASE_URL`: Public origin used to build `image_url` (for example `http://127.0.0.1:5004` locally and `https://api-jugnu.creatingdecore.com` in production; falls back to relative `/media/...` URLs when unset).
- `MAX_IMAGE_UPLOAD_BYTES=5242880`: Maximum upload size in bytes (5 MB default).
- **Allowed formats**: `JPEG`, `PNG`, and `WEBP` verified by actual Pillow decoding (SVG, HTML, executables, and corrupted files are rejected).
- **Docker persistence**: Both `docker-compose.yml` and `.gitlab-ci.yml` mount named volume `jugnuarts_media:/app/media` so uploaded images survive container rebuilds, restarts, and rollbacks. Never run `docker volume rm` on `jugnuarts_media`.

#### Admin Category CRUD & Image Endpoints (`Authorization: Bearer <admin-token>`)

- `POST /admin/categories`: Create category (`201`; auto-generates unique slug with `-2`/`-3` suffix when omitted; `409` on duplicate name or duplicate explicit slug).
- `GET /admin/categories`: List all categories with `product_count` and `primary_image_url`.
- `GET /admin/categories/{category_id}`: Get category details including `images` and `product_count` (`404` if missing).
- `PATCH /admin/categories/{category_id}`: Partial update (`name`/`slug`); updating `name` without `slug` automatically regenerates a unique slug from the new name, explicit `slug` takes precedence or updates slug alone, and renaming transactionally updates `items.category` on all linked products while keeping their `category_id` intact (`400` on empty/null, `409` on conflict, `404` if missing).
- `DELETE /admin/categories/{category_id}`: Returns `409` if products remain linked; otherwise deletes the category, its `category_images` rows, and its physical files (`204`).
- `POST /admin/products/{product_id}/images` | `GET` | `PUT /{image_id}` | `DELETE /{image_id}`
- `POST /admin/categories/{category_id}/images` | `GET` | `PUT /{image_id}` | `DELETE /{image_id}`

#### Two-Step Product Create & Dedicated Image Upload Workflow

1. **Create the product** (`POST /items/`) using an existing `category_id` (legacy `category` string and `image` URL fields are rejected with `422`):

```json
{
  "name": "Decorative Wall Hanging",
  "description": "Handcrafted decorative wall hanging",
  "price": 1500,
  "is_featured": false,
  "stock": 20,
  "category_id": 1
}
```

2. **Upload primary and gallery images** (`POST /admin/products/{product_id}/images`, `multipart/form-data`): the first uploaded image automatically becomes primary; subsequent uploads preserve it unless `is_primary=true` is passed.

Example `multipart/form-data` upload:

```sh
curl -X POST "http://127.0.0.1:5004/admin/products/1/images" \
  -H "Authorization: Bearer <ADMIN_JWT>" \
  -F "file=@vase.webp" \
  -F "is_primary=true" \
  -F "sort_order=0"
```

Example response (`201 Created`):

```json
{
  "id": 1,
  "product_id": 1,
  "image_url": "http://127.0.0.1:5004/media/products/<uuid>.webp",
  "original_filename": "vase.webp",
  "content_type": "image/webp",
  "size_bytes": 48210,
  "is_primary": true,
  "sort_order": 0,
  "created_at": "2026-12-04T11:30:00Z",
  "updated_at": "2026-12-04T11:30:00Z"
}
```

#### Public Read-Only APIs (No Authentication)

- `GET /public/products` and `GET /public/products/{product_id}` (returns authoritative `category_details`, `category`, `category_name` from `category_rel`, uploaded `images`, `primary_image_url`, and read-only `image` alias falling back to legacy `Item.image` only when no `ProductImage` rows exist; never exposes `stock`).
- `GET /public/products/{product_id}/images`
- `GET /public/categories` and `GET /public/categories/{category_id}` (returns `primary_image_url`, `images`, and associated `products`).
- `GET /public/categories/{category_id}/images`
- `GET /media/products/<filename>` and `GET /media/categories/<filename>` (FastAPI static mount).

#### Troubleshooting Uploads & Storage

- `400`: Empty file, negative `sort_order`, or corrupted/unreadable image data.
- `401`/`403`: Missing, expired, revoked, or non-admin JWT token.
- `404`: Missing product, category, or mismatched parent/image ID.
- `413`: Upload exceeds `MAX_IMAGE_UPLOAD_BYTES` (5 MB default).
- `415`: Unsupported format (only JPEG, PNG, WEBP raster images are accepted).

## Push to GitLab

```
git remote add origin http://gitlab.internal-aumble.com/customer/creating-decore/jugnu-arts-backend.git
git branch -M main
git push -u origin main
```

## Integrate with your tools

- [ ] [Set up project integrations](http://gitlab.internal-aumble.com/customer/creating-decore/jugnu-arts-backend/-/settings/integrations)

## Collaborate with your team

- [ ] [Invite team members and collaborators](https://docs.gitlab.com/ee/user/project/members/)
- [ ] [Create a new merge request](https://docs.gitlab.com/ee/user/project/merge_requests/creating_merge_requests.html)
- [ ] [Automatically close issues from merge requests](https://docs.gitlab.com/ee/user/project/issues/managing_issues.html#closing-issues-automatically)
- [ ] [Enable merge request approvals](https://docs.gitlab.com/ee/user/project/merge_requests/approvals/)
- [ ] [Set auto-merge](https://docs.gitlab.com/user/project/merge_requests/auto_merge/)

## Test and Deploy

Use the built-in continuous integration in GitLab.

- [ ] [Get started with GitLab CI/CD](https://docs.gitlab.com/ee/ci/quick_start/)
- [ ] [Analyze your code for known vulnerabilities with Static Application Security Testing (SAST)](https://docs.gitlab.com/ee/user/application_security/sast/)
- [ ] [Deploy to Kubernetes, Amazon EC2, or Amazon ECS using Auto Deploy](https://docs.gitlab.com/ee/topics/autodevops/requirements.html)
- [ ] [Use pull-based deployments for improved Kubernetes management](https://docs.gitlab.com/ee/user/clusters/agent/)
- [ ] [Set up protected environments](https://docs.gitlab.com/ee/ci/environments/protected_environments.html)

***

# Editing this README

When you're ready to make this README your own, just edit this file and use the handy template below (or feel free to structure it however you want - this is just a starting point!). Thanks to [makeareadme.com](https://www.makeareadme.com/) for this template.

## Suggestions for a good README

Every project is different, so consider which of these sections apply to yours. The sections used in the template are suggestions for most open source projects. Also keep in mind that while a README can be too long and detailed, too long is better than too short. If you think your README is too long, consider utilizing another form of documentation rather than cutting out information.

## Name
Choose a self-explaining name for your project.

## Description
Let people know what your project can do specifically. Provide context and add a link to any reference visitors might be unfamiliar with. A list of Features or a Background subsection can also be added here. If there are alternatives to your project, this is a good place to list differentiating factors.

## Badges
On some READMEs, you may see small images that convey metadata, such as whether or not all the tests are passing for the project. You can use Shields to add some to your README. Many services also have instructions for adding a badge.

## Visuals
Depending on what you are making, it can be a good idea to include screenshots or even a video (you'll frequently see GIFs rather than actual videos). Tools like ttygif can help, but check out Asciinema for a more sophisticated method.

## Installation
Within a particular ecosystem, there may be a common way of installing things, such as using Yarn, NuGet, or Homebrew. However, consider the possibility that whoever is reading your README is a novice and would like more guidance. Listing specific steps helps remove ambiguity and gets people to using your project as quickly as possible. If it only runs in a specific context like a particular programming language version or operating system or has dependencies that have to be installed manually, also add a Requirements subsection.

## Usage
Use examples liberally, and show the expected output if you can. It's helpful to have inline the smallest example of usage that you can demonstrate, while providing links to more sophisticated examples if they are too long to reasonably include in the README.

## Support
Tell people where they can go to for help. It can be any combination of an issue tracker, a chat room, an email address, etc.

## Roadmap
If you have ideas for releases in the future, it is a good idea to list them in the README.

## Contributing
State if you are open to contributions and what your requirements are for accepting them.

For people who want to make changes to your project, it's helpful to have some documentation on how to get started. Perhaps there is a script that they should run or some environment variables that they need to set. Make these steps explicit. These instructions could also be useful to your future self.

You can also document commands to lint the code or run tests. These steps help to ensure high code quality and reduce the likelihood that the changes inadvertently break something. Having instructions for running tests is especially helpful if it requires external setup, such as starting a Selenium server for testing in a browser.

## Authors and acknowledgment
Show your appreciation to those who have contributed to the project.

## License
For open source projects, say how it is licensed.

## Project status
If you have run out of energy or time for your project, put a note at the top of the README saying that development has slowed down or stopped completely. Someone may choose to fork your project or volunteer to step in as a maintainer or owner, allowing your project to keep going. You can also make an explicit request for maintainers.
