"""Seed demo billers and services after migrations (idempotent)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.biller_catalog.demo_seed import seed_demo_catalog  # noqa: E402
from app.shared.db import SessionLocal  # noqa: E402


def main() -> None:
    with SessionLocal.begin() as session:
        seed_demo_catalog(session)


if __name__ == "__main__":
    main()
