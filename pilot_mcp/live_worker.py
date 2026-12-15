"""Detached live HTTP queue worker."""
from __future__ import annotations

import argparse

from .live_queue import run_worker
from .store import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--group", required=True)
    args = parser.parse_args()
    run_worker(Store(args.db), args.tenant, args.group)


if __name__ == "__main__":
    main()
