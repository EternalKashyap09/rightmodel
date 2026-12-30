from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

SessionMaker = async_sessionmaker[AsyncSession]


def make_engine(database_url: str) -> AsyncEngine:
    # pool_pre_ping replaces connections that a hosted database closed while we were idle.
    return create_async_engine(
        database_url, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_timeout=5
    )


def make_sessionmaker(engine: AsyncEngine) -> SessionMaker:
    return async_sessionmaker(engine, expire_on_commit=False)
