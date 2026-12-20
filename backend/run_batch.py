"""Reproducible batch recovery simulation runner with holdout control group.

Usage:
    python run_batch.py --size 500 --seed 42 --profile demo --out batch_report.csv
"""

from __future__ import annotations

import argparse
import csv
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services.batch_service import execute_batch_simulation


def run_batch(
    *,
    size: int = 500,
    seed: int = 42,
    holdout_rate: float = 0.10,
    profile: str = "strict",
    out_csv: str | None = None,
) -> dict:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with Session() as db:
        report = execute_batch_simulation(
            db,
            size=size,
            seed=seed,
            holdout_rate=holdout_rate,
            profile=profile,
            persist_run=False,
        )

    csv_rows = report.pop("csv_rows", [])
    if out_csv:
        with open(out_csv, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["order_id", "segment", "scenario", "amount_paise", "group", "action_type", "policy_status", "recovered"])
            writer.writerows(csv_rows)

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run RecoverAI bounded batch simulation")
    parser.add_argument("--size", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--holdout-rate", type=float, default=0.10)
    parser.add_argument("--profile", type=str, default="demo", choices=["demo", "strict"])
    parser.add_argument("--out", type=str, default=None)
    args = parser.parse_args()
    result = run_batch(
        size=args.size,
        seed=args.seed,
        holdout_rate=args.holdout_rate,
        profile=args.profile,
        out_csv=args.out,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
