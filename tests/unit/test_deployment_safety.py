import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Boolean, Column, Integer, MetaData, String, Table, create_engine, text


REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_unique_email_migration():
    migration_path = (
        REPO_ROOT
        / "alembic"
        / "versions"
        / "f4a5b6c7d8e9_add_unique_lower_email_index.py"
    )
    spec = importlib.util.spec_from_file_location("f4a5b6c7d8e9_migration", migration_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_legacy_users_table(engine):
    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("email", String),
        Column("hashed_password", String),
        Column("is_admin", Boolean, default=False),
        Column("Name", String, nullable=False),
        Column("Phone_Number", String, nullable=True, unique=True),
    )
    metadata.create_all(engine)


def test_migration_creates_unique_lower_email_index_when_clean(tmp_path, capsys):
    db_file = tmp_path / "clean_users.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_legacy_users_table(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO users (id, email, hashed_password, is_admin, "Name") '
                "VALUES (1, 'owner@example.com', 'hash1', 1, 'Owner'), "
                "(2, 'user@example.com', 'hash2', 0, 'User')"
            )
        )

    migration = _load_unique_email_migration()
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()
        exists = migration._index_exists(conn)

    output = capsys.readouterr().out
    assert exists is True
    assert "created" in output.lower()
    engine.dispose()


def test_migration_skips_index_and_reports_duplicates_without_modifying_rows(tmp_path, capsys):
    db_file = tmp_path / "dup_users.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_legacy_users_table(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO users (id, email, hashed_password, is_admin, "Name") '
                "VALUES (1, 'Admin@example.com', 'secret-hash-1', 1, 'Admin One'), "
                "(2, 'admin@example.com', 'secret-hash-2', 0, 'Legacy Duplicate'), "
                "(3, 'other@example.com', 'secret-hash-3', 0, 'Other')"
            )
        )

    migration = _load_unique_email_migration()
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()
        exists = migration._index_exists(conn)
        rows = conn.execute(
            text('SELECT id, email, hashed_password, is_admin, "Name" FROM users ORDER BY id')
        ).fetchall()

    output = capsys.readouterr().out
    assert exists is False
    assert "was not created" in output.lower()
    assert "Admin@example.com" in output
    assert "admin@example.com" in output
    assert "secret-hash" not in output
    assert [(r.id, r.email, r.hashed_password, bool(r.is_admin), r.Name) for r in rows] == [
        (1, "Admin@example.com", "secret-hash-1", True, "Admin One"),
        (2, "admin@example.com", "secret-hash-2", False, "Legacy Duplicate"),
        (3, "other@example.com", "secret-hash-3", False, "Other"),
    ]
    engine.dispose()


def test_alembic_single_head_includes_latest_migrations():
    from alembic.script import ScriptDirectory

    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["i7d8e9f0a1b2"]
    revisions = {rev.revision for rev in script.walk_revisions()}
    assert {"f4a5b6c7d8e9", "g5b6c7d8e9f0", "h6c7d8e9f0a1", "i7d8e9f0a1b2"}.issubset(revisions)


def test_gitlab_ci_validates_vars_and_runs_preflight_before_replacement():
    ci_text = (REPO_ROOT / ".gitlab-ci.yml").read_text()

    for required_var in (
        "DATABASE_URL",
        "ADMIN_SEED_EMAIL",
        "ADMIN_SEED_PASSWORD",
        "ADMIN_SEED_NAME",
        "JWT_SECRET_KEY",
        "JWT_ALGORITHM",
        "CORS_ORIGINS",
        "MEDIA_VOLUME_NAME",
        "MEDIA_ROOT",
        "MEDIA_BASE_URL",
        "MAX_IMAGE_UPLOAD_BYTES",
    ):
        assert required_var in ci_text

    assert "docker-prod-pve3" in ci_text
    assert "- main" in ci_text
    assert "admin123" in ci_text  # Explicitly rejected in before_script guard
    assert "${IMAGE_NAME}:${CI_COMMIT_SHORT_SHA}" in ci_text
    assert "${MEDIA_VOLUME_NAME}:/app/media" in ci_text
    assert "docker volume rm" not in ci_text

    preflight_pos = ci_text.index("Preflight initialization succeeded.")
    stop_pos = ci_text.index('docker stop "${CONTAINER_NAME}"')
    rollback_pos = ci_text.index("rollback()")
    assert preflight_pos < stop_pos < rollback_pos


def test_docker_compose_mounts_persistent_media_volume():
    compose_text = (REPO_ROOT / "docker-compose.yml").read_text()
    assert "jugnuarts_media:/app/media" in compose_text
    assert "jugnuarts_media:" in compose_text
    assert "MEDIA_ROOT" in compose_text


def test_entrypoint_runs_migrations_and_seed_before_exec():
    entrypoint_text = (REPO_ROOT / "scripts" / "entrypoint.sh").read_text()
    assert "alembic upgrade head" in entrypoint_text
    assert "python -m scripts.seed_admin" in entrypoint_text
    assert entrypoint_text.index("alembic upgrade head") < entrypoint_text.index(
        "python -m scripts.seed_admin"
    )
    assert 'exec "$@"' in entrypoint_text
