"""Credential-safe PostgreSQL verification and one-time schema initialization.

Usage: ``python -m dealscout.db_admin verify`` or ``python -m dealscout.db_admin init``.
The command never prints the connection URL, host, username, or credentials.
"""
from __future__ import annotations

import argparse

from config import get_settings
from dealscout.database import (
    database_error_message,
    database_status,
    get_engine,
    init_db,
    reset_engine,
    verify_database,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify or initialize the DealScout PostgreSQL schema")
    parser.add_argument("command", choices=("verify", "init"), nargs="?", default="verify")
    args = parser.parse_args(argv)
    settings = get_settings()
    if not settings.is_remote_database:
        print("Refusing: DATABASE_URL is not PostgreSQL.")
        return 2
    try:
        engine = get_engine(settings.database_url, settings.database_schema)
        if args.command == "init":
            init_db(engine, settings.database_schema)
            print("Application schema initialization completed.")
        verification = verify_database(engine, settings.database_schema)
        status = database_status(engine, settings.database_schema)
        print(
            f"Connection verified: backend={verification.backend}, driver={verification.driver}, "
            f"TLS={verification.tls_active}, pool={verification.pool_class}."
        )
        print(f"Application tables: {len(status['tables'])}/6.")
        print("Record counts: " + ", ".join(f"{name}={count}" for name, count in status["counts"].items()))
        print(f"Application tables in public schema: {len(status['app_tables_in_public'])}.")
        print(f"Unauthorized SQL roles with schema usage: {len(status['unauthorized_schema_roles'])}.")
        return 0
    except Exception as exc:
        print(database_error_message(exc))
        return 1
    finally:
        reset_engine()


if __name__ == "__main__":
    raise SystemExit(main())
