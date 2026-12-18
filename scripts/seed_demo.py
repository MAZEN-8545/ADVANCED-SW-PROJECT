"""Seed demo billers and services after migrations (idempotent)."""

from app.biller_catalog.demo_seed import seed_demo_catalog
from app.shared.db import SessionLocal


def main() -> None:
    with SessionLocal.begin() as session:
        seed_demo_catalog(session)


if __name__ == "__main__":
    main()
