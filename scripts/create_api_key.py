"""Create or disable an API key.

uv run python -m scripts.create_api_key create my-app --per-minute 60 --daily-usd 1
uv run python -m scripts.create_api_key disable <key id>
"""

import argparse
import asyncio
import uuid
from decimal import Decimal

from app.core.security import keyed_hash, new_api_key
from app.core.settings import get_settings
from app.db.models import ApiKey
from app.db.session import make_engine, make_sessionmaker


async def run(args: argparse.Namespace) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        async with make_sessionmaker(engine).begin() as session:
            if args.action == "disable":
                found = await session.get(ApiKey, args.key_id)
                if found is None:
                    raise SystemExit("No key has that ID.")
                found.is_active = False
                print(f"Disabled {found.name}.")
                return
            key = new_api_key()
            row = ApiKey(
                id=uuid.uuid4(),
                key_hash=keyed_hash(settings.hash_secret.get_secret_value(), "api_key", key),
                name=args.name,
                rate_limit_per_minute=args.per_minute,
                daily_budget_usd=args.daily_usd,
            )
            session.add(row)
        print(f"Key ID:  {row.id}\nAPI key: {key}\nSave the key now. It cannot be shown again.")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or disable an API key.")
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("name")
    create.add_argument("--per-minute", type=int, default=60)
    create.add_argument("--daily-usd", type=Decimal, default=Decimal("1"))
    disable = actions.add_parser("disable")
    disable.add_argument("key_id", type=uuid.UUID)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
