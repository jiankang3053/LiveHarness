"""Run all offline engineering benchmarks and write JSON + summary to data/benchmarks/latest.json."""

from __future__ import annotations

import json

from liveharness.benchmarks import run_all_offline_benchmarks
from liveharness.config import get_data_dir


def main() -> None:
    report = run_all_offline_benchmarks(save=True)
    out_path = get_data_dir() / "benchmarks" / "latest.json"
    print(f"Saved offline benchmark report -> {out_path}")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
