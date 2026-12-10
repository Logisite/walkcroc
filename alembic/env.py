"""Alembic environment for the leadcrawler SQLite stores (graph + frontier).

The stores are created/migrated declaratively so a fresh checkout can
`alembic upgrade head` to a working graph.db/frontier.db. Runtime code
(the app stores) still self-creates tables if missing — migrations are
for schema evolution, not a boot requirement.
"""
from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Point at the live graph DB unless LEADCRAWLER_DB overrides it.
_db = os.environ.get("LEADCRAWLER_DB")
if _db:
    config.set_main_option("sqlalchemy.url", f"sqlite:///{_db}")

target_metadata = None  # stores manage their own DDL; alembic owns evolution


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
