"""Command line interface for the ASIC monitor."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict

from .config import MinerConfig, MonitorConfig, TelegramConfig
from .monitor import MinerMonitor


def _load_config(path: Path) -> MonitorConfig:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    miners = [MinerConfig(**miner) for miner in data.get("miners", [])]
    telegram: Dict[str, Any] | None = data.get("telegram")
    telegram_cfg = TelegramConfig(**telegram) if telegram else None
    return MonitorConfig(
        miners=miners,
        poll_interval=_parse_timedelta(data.get("poll_interval", 30)),
        inactivity_threshold=_parse_timedelta(data.get("inactivity_threshold", 900)),
        hash_rate_floor=float(data.get("hash_rate_floor", 0)),
        telegram=telegram_cfg,
    )


def _parse_timedelta(value: Any):
    from datetime import timedelta

    if isinstance(value, (int, float)):
        return timedelta(seconds=float(value))
    if isinstance(value, str) and value.endswith("s"):
        return timedelta(seconds=float(value[:-1]))
    if isinstance(value, str) and value.endswith("m"):
        return timedelta(minutes=float(value[:-1]))
    if isinstance(value, str) and value.endswith("h"):
        return timedelta(hours=float(value[:-1]))
    raise ValueError(f"Unsupported duration format: {value}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor ASIC miners and send alerts.")
    parser.add_argument("config", type=Path, help="Path to JSON configuration file")
    args = parser.parse_args()

    config = _load_config(args.config)
    monitor = MinerMonitor(config)
    monitor.monitor_forever()


if __name__ == "__main__":
    main()

