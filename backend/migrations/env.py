from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from rankwise.config import Settings
from rankwise.db.models import Base

config = context.config


def run_migrations() -> None:
    # Tests set the URL on the Alembic config; everything else uses the environment.
    url = config.attributes.get("database_url") or Settings().database_url
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if config.config_file_name is not None and "database_url" not in config.attributes:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

run_migrations()
