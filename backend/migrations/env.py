from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import tracely.infrastructure.db.chatgpt  # noqa: F401
import tracely.infrastructure.db.autopilot  # noqa: F401
import tracely.infrastructure.db.dashboards  # noqa: F401
import tracely.infrastructure.db.fixes  # noqa: F401
import tracely.infrastructure.db.inbox  # noqa: F401
import tracely.infrastructure.db.judge_monitor  # noqa: F401
import tracely.infrastructure.db.models  # noqa: F401  (register tables on Base.metadata)
import tracely.infrastructure.db.scenario_library  # noqa: F401
import tracely.infrastructure.db.twins  # noqa: F401
from tracely.config import settings
from tracely.infrastructure.db.base import Base

config = context.config
config.set_main_option("sqlalchemy.url", settings.alembic_database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.alembic_database_url,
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
