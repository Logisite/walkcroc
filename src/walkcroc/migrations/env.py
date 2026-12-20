"""Alembic environment: one version table per store (frontier.db, graph.db)."""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine

from walkcroc.kernel.frontier.models import FrontierBase
from walkcroc.kernel.graph.models import GraphBase

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

OUT_DIR = Path(os.environ.get("WALKCROC_OUT_DIR", "data"))

TARGETS = (
    ("frontier.db", FrontierBase.metadata),
    ("graph.db", GraphBase.metadata),
)


def run_migrations_online() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, metadata in TARGETS:
        url = f"sqlite:///{OUT_DIR / filename}"
        engine = create_engine(url)
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=metadata,
                render_as_batch=True,
            )
            with context.begin_transaction():
                context.run_migrations()
        engine.dispose()


def run_migrations_offline() -> None:
    msg = "offline migrations are not supported for the dual-store layout"
    raise RuntimeError(msg)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
