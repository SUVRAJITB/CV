"""Configuration models for the ASIC monitor."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Dict, List, Optional


@dataclass
class TelegramConfig:
    """Telegram alert configuration."""

    bot_token: str
    chat_id: str
    notify_restarts: bool = True
    notify_status: bool = True


@dataclass
class MinerConfig:
    """Represents a single miner instance."""

    host: str
    name: Optional[str] = None
    firmware: str = "auto"
    username: Optional[str] = None
    password: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)
    restart_endpoint: Optional[str] = None
    hash_rate_floor: float = 0.0
    max_inactive_duration: timedelta = timedelta(minutes=10)

    def label(self) -> str:
        """Return a human readable identifier for the miner."""

        return self.name or self.host


@dataclass
class MonitorConfig:
    """Configuration for the ASIC monitor service."""

    miners: List[MinerConfig]
    poll_interval: timedelta = timedelta(seconds=30)
    telegram: Optional[TelegramConfig] = None
    inactivity_threshold: timedelta = timedelta(minutes=15)
    hash_rate_floor: float = 0.0

    def miner_by_host(self, host: str) -> Optional[MinerConfig]:
        for miner in self.miners:
            if miner.host == host:
                return miner
        return None
