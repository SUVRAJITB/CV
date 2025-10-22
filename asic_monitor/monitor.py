"""Monitoring loop for ASIC miners."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, Optional
from urllib.error import URLError

from .clients import MinerClient, MinerStatus
from .config import MinerConfig, MonitorConfig, TelegramConfig

LOGGER = logging.getLogger(__name__)


@dataclass
class AlertState:
    """Keeps track of alert thresholds per miner."""

    last_alert: Optional[datetime] = None
    restart_count: int = 0


class TelegramNotifier:
    """Send notifications via Telegram."""

    def __init__(self, config: TelegramConfig):
        self.config = config

    def send(self, message: str) -> None:
        import json
        from urllib import request

        payload = json.dumps({"chat_id": self.config.chat_id, "text": message}).encode()
        url = f"https://api.telegram.org/bot{self.config.bot_token}/sendMessage"
        req = request.Request(url, data=payload, method="POST", headers={"Content-Type": "application/json"})
        with request.urlopen(req, timeout=10):
            pass


class MinerMonitor:
    """Main monitor class that ties together configuration and clients."""

    def __init__(self, config: MonitorConfig):
        self.config = config
        self._clients: Dict[str, MinerClient] = {}
        self._alert_state: Dict[str, AlertState] = {}
        self._stop_event = threading.Event()
        self._notifier = TelegramNotifier(config.telegram) if config.telegram else None

    def _client_for(self, miner: MinerConfig) -> MinerClient:
        if miner.host not in self._clients:
            self._clients[miner.host] = MinerClient(miner)
        return self._clients[miner.host]

    def _alert_for(self, miner: MinerConfig) -> AlertState:
        if miner.host not in self._alert_state:
            self._alert_state[miner.host] = AlertState()
        return self._alert_state[miner.host]

    def stop(self) -> None:
        self._stop_event.set()

    def monitor_forever(self) -> None:
        LOGGER.info("Starting ASIC monitor for %d miners", len(self.config.miners))
        while not self._stop_event.is_set():
            self.poll_all()
            self._stop_event.wait(self.config.poll_interval.total_seconds())

    def poll_all(self) -> None:
        for miner in self.config.miners:
            try:
                self._poll_miner(miner)
            except URLError:
                LOGGER.warning("Unable to reach miner %s", miner.label())
                self._handle_inactive(miner, None, reason="connection failure")
            except Exception as exc:  # pylint: disable=broad-except
                LOGGER.exception("Unexpected error polling %s: %s", miner.label(), exc)
                self._handle_inactive(miner, None, reason="unexpected error")

    def _poll_miner(self, miner: MinerConfig) -> None:
        client = self._client_for(miner)
        status = client.fetch_status()
        LOGGER.debug("Fetched status for %s: %s", miner.label(), status)

        if status.hash_rate < max(miner.hash_rate_floor, self.config.hash_rate_floor):
            LOGGER.warning("Miner %s below hash rate floor: %.2f", miner.label(), status.hash_rate)
            self._handle_inactive(miner, status, reason="hashrate below floor")
            return

        now = datetime.now(timezone.utc)
        inactive_cutoff = now - max(miner.max_inactive_duration, self.config.inactivity_threshold)
        if status.is_inactive(inactive_cutoff):
            LOGGER.warning("Miner %s considered inactive", miner.label())
            self._handle_inactive(miner, status, reason="no share activity")
            return

        self._alert_for(miner).last_alert = now
        LOGGER.info("Miner %s OK - %.2f GH/s, %d accepted", miner.label(), status.hash_rate, status.accepted_shares)
        if self._notifier and self.config.telegram and self.config.telegram.notify_status:
            self._notifier.send(
                f"✅ {miner.label()} OK - {status.hash_rate:.2f} GH/s, accepted: {status.accepted_shares}, rejected: {status.rejected_shares}"
            )

    def _handle_inactive(self, miner: MinerConfig, status: Optional[MinerStatus], *, reason: str) -> None:
        alert_state = self._alert_for(miner)
        now = datetime.now(timezone.utc)
        if self._should_restart(miner, alert_state):
            LOGGER.info("Restarting miner %s due to %s", miner.label(), reason)
            self._restart(miner)
            alert_state.restart_count += 1
            if self._notifier and self.config.telegram and self.config.telegram.notify_restarts:
                self._notifier.send(f"♻️ Restarted {miner.label()} ({reason})")
        else:
            LOGGER.debug("Restart for %s suppressed to avoid flapping", miner.label())

        if self._notifier:
            hash_rate = status.hash_rate if status else 0.0
            accepted = status.accepted_shares if status else 0
            message = (
                f"⚠️ Alert: {miner.label()} {reason}. Hashrate: {hash_rate:.2f} GH/s, accepted: {accepted}, "
                f"restart count: {alert_state.restart_count}"
            )
            self._notifier.send(message)
        alert_state.last_alert = now

    def _should_restart(self, miner: MinerConfig, state: AlertState) -> bool:
        if state.last_alert is None:
            return True
        cooldown = timedelta(minutes=5)
        return datetime.now(timezone.utc) - state.last_alert > cooldown

    def _restart(self, miner: MinerConfig) -> None:
        client = self._client_for(miner)
        try:
            client.restart()
        except Exception as exc:  # pylint: disable=broad-except
            LOGGER.error("Failed to restart miner %s: %s", miner.label(), exc)


def load_miners(configs: Iterable[Dict[str, str]]) -> Iterable[MinerConfig]:
    """Utility to load miners from a simple dict sequence."""

    miners = []
    for cfg in configs:
        miners.append(
            MinerConfig(
                host=cfg["host"],
                name=cfg.get("name"),
                firmware=cfg.get("firmware", "auto"),
                username=cfg.get("username"),
                password=cfg.get("password"),
                restart_endpoint=cfg.get("restart_endpoint"),
                hash_rate_floor=float(cfg.get("hash_rate_floor", 0)),
            )
        )
    return miners


def run_monitor(config: MonitorConfig) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    monitor = MinerMonitor(config)
    try:
        monitor.monitor_forever()
    except KeyboardInterrupt:
        LOGGER.info("Monitor stopped by user")
    finally:
        monitor.stop()

