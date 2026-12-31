"""Migrations: they build exactly the models' schema, and the latest one can be undone."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext

from evokai.core.config import Settings
from evokai.db.models import Base

ROOT = Path(__file__).resolve().parents[1]


def _config(db: Path) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["settings"] = Settings(database_url=f"sqlite+aiosqlite:///{db}")
    return cfg


def _diff(db: Path) -> list[object]:
    engine = sa.create_engine(f"sqlite:///{db}")
    try:
        with engine.connect() as c:
            ctx = MigrationContext.configure(c, opts={"compare_type": True})
            return [
                d
                for d in compare_metadata(ctx, Base.metadata)
                if not (isinstance(d, tuple) and "alembic_version" in str(d))
            ]
    finally:
        engine.dispose()


def test_migrations_build_the_models_schema_and_the_latest_is_reversible(tmp_path: Path) -> None:
    db = tmp_path / "migrated.db"
    cfg = _config(db)
    command.upgrade(cfg, "head")
    assert _diff(db) == []
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")
    assert _diff(db) == []


def test_prompt_versions_stored_before_handlebars_become_legacy(tmp_path: Path) -> None:
    db = tmp_path / "prompts.db"
    cfg = _config(db)
    command.upgrade(cfg, "0031")
    engine = sa.create_engine(f"sqlite:///{db}")
    try:
        with engine.begin() as c:
            c.execute(
                sa.text(
                    "INSERT INTO evokai_prompts"
                    " (id, application_id, name, version, text, created_at)"
                    " VALUES ('p1', 'a1', 'base', 1, 'Today is {date}.', '2026-11-01')"
                )
            )
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            syntax = c.execute(sa.text("SELECT template_syntax FROM evokai_prompts")).scalar_one()
        assert syntax == "legacy"
    finally:
        engine.dispose()


def test_the_keys_there_are_get_the_author_the_audit_log_knows(tmp_path: Path) -> None:
    db = tmp_path / "authors.db"
    cfg = _config(db)
    command.upgrade(cfg, "gw03")
    engine = sa.create_engine(f"sqlite:///{db}")
    at = datetime(2026, 11, 1, tzinfo=UTC)
    try:
        with engine.begin() as c:
            meta = sa.MetaData()
            meta.reflect(c, only=["evokai_api_keys", "evokai_audit_log", "evokai_console_users"])

            def put(table: str, **values: object) -> None:
                t = meta.tables[f"evokai_{table}"]
                filled: dict[str, object] = {}
                for col in t.columns:
                    if col.name in values:
                        filled[col.name] = values[col.name]
                    elif not col.nullable and not isinstance(col.type, sa.Integer):
                        kind = col.type
                        date, json = isinstance(kind, sa.DateTime), isinstance(kind, sa.JSON)
                        filled[col.name] = (
                            at if date else {} if json else False if _flag(kind) else "x"
                        )
                c.execute(t.insert().values(**filled))

            for n, email in (("u1", "one@"), ("u2", "two@"), ("u3", "TWO@")):
                put("console_users", id=n, email=email, sub=n)
            admin = "abcdefgh-0000"
            for key_id, label in (
                ("by-one", "a"), ("by-two", "b"), ("by-admin", "c"), ("first", "console"),
                ("boot", "bootstrap"), ("lost", "d"), (admin, "e"),
            ):  # fmt: skip
                put(
                    "api_keys", id=key_id, prefix=f"p-{key_id}", label=label,
                    application_id="app", kind="srv",
                )  # fmt: skip
            for n, (actor, action, target) in enumerate((
                ("sso:one@", "key.create", "p-by-one"),
                ("sso:two@", "key.create", "p-by-two"),  # two people have it: nobody
                ("admin-key:abcdefgh", "key.rotate", "p-by-admin"),
                ("mcp:sso:one@", "key.create", f"p-{admin}"),
                ("operator-key", "application.create", "app"),
            )):
                more = {"id": n + 1} if _number(meta.tables["evokai_audit_log"].c.id) else {}
                put(
                    "audit_log", actor=actor, action=action, target=target,
                    application_id="app", **({"id": f"e{n}"} | more),
                )  # fmt: skip
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            rows = c.execute(sa.text("SELECT id, author FROM evokai_api_keys")).all()
        assert dict(tuple(r) for r in rows) == {
            "by-one": "u1", "by-two": None, "by-admin": admin, "first": "operator",
            "boot": "config", "lost": None, admin: "u1",
        }  # fmt: skip
    finally:
        engine.dispose()


def _flag(kind: object) -> bool:
    return isinstance(kind, sa.Boolean)


def _number(column: sa.Column[object]) -> bool:
    return isinstance(column.type, sa.Integer)
