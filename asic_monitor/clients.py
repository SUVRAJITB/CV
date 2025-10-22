"""Clients for interacting with different ASIC firmware APIs."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from .config import MinerConfig

LOGGER = logging.getLogger(__name__)


@dataclass
class MinerStatus:
    """Normalized miner status information."""

    hash_rate: float
    accepted_shares: int
    rejected_shares: int
    last_share_time: Optional[datetime]
    temperature: Optional[float] = None
    fan_speed: Optional[float] = None
    raw: Dict[str, Any] = None

    def is_inactive(self, threshold: datetime) -> bool:
        if self.last_share_time is None:
            return True
        return self.last_share_time < threshold


class MinerClient:
    """Base HTTP client for interacting with a miner."""

    def __init__(self, config: MinerConfig):
        self.config = config

    # Mapping of firmware to known endpoints
    FIRMWARE_ENDPOINTS = {
        "braiins": "/bosminer/api/status",
        "vnish": "/cgi-bin/get_miner_status.cgi",
        "antminer": "/cgi-bin/minerStatus.cgi",
    }

    RESTART_ENDPOINTS = {
        "braiins": "/bosminer/api/restart",
        "vnish": "/cgi-bin/reboot.cgi",
        "antminer": "/cgi-bin/reboot.cgi",
    }

    def _build_request(self, endpoint: str, method: str = "GET", data: Optional[bytes] = None) -> Request:
        url = urljoin(f"http://{self.config.host}", endpoint)
        headers = {"User-Agent": "asic-monitor/1.0"}
        if self.config.username and self.config.password:
            credentials = f"{self.config.username}:{self.config.password}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode()
        request = Request(url, data=data, method=method, headers=headers)
        return request

    def _request(self, endpoint: str, method: str = "GET", data: Optional[bytes] = None) -> Dict[str, Any]:
        request = self._build_request(endpoint, method, data)
        try:
            with urlopen(request, timeout=10) as response:
                payload = response.read()
        except HTTPError as exc:
            LOGGER.error("HTTP error while requesting %s: %s", endpoint, exc)
            raise
        except URLError as exc:
            LOGGER.error("Connection error while requesting %s: %s", endpoint, exc)
            raise
        if payload:
            try:
                return json.loads(payload.decode())
            except json.JSONDecodeError:
                LOGGER.debug("Received non-JSON payload from %s", endpoint)
                return {"raw": payload.decode(errors="ignore")}
        return {}

    def detect_firmware(self) -> str:
        if self.config.firmware != "auto":
            return self.config.firmware
        for firmware, endpoint in self.FIRMWARE_ENDPOINTS.items():
            try:
                self._request(endpoint)
            except Exception:  # pylint: disable=broad-except
                continue
            LOGGER.debug("Detected firmware %s for miner %s", firmware, self.config.label())
            return firmware
        raise RuntimeError(f"Unable to detect firmware for miner {self.config.label()}")

    def fetch_status(self) -> MinerStatus:
        firmware = self.detect_firmware()
        endpoint = self.FIRMWARE_ENDPOINTS.get(firmware, "/cgi-bin/minerStatus.cgi")
        data = self._request(endpoint)
        return self._normalize_status(firmware, data)

    def _normalize_status(self, firmware: str, data: Dict[str, Any]) -> MinerStatus:
        normalizers = {
            "braiins": self._normalize_braiins,
            "vnish": self._normalize_vnish,
            "antminer": self._normalize_antminer,
        }
        normalizer = normalizers.get(firmware, self._normalize_antminer)
        return normalizer(data)

    def _normalize_braiins(self, data: Dict[str, Any]) -> MinerStatus:
        bosminer = data.get("bosminer", {})
        stats = bosminer.get("hashrate", {})
        performance = stats.get("performance", {})
        last_share = bosminer.get("last_share_time")
        last_share_time = datetime.fromtimestamp(last_share) if last_share else None
        return MinerStatus(
            hash_rate=float(performance.get("rolling_avg_5m", 0)),
            accepted_shares=int(bosminer.get("accepted", 0)),
            rejected_shares=int(bosminer.get("rejected", 0)),
            last_share_time=last_share_time,
            temperature=bosminer.get("temperature"),
            fan_speed=bosminer.get("fan_speed"),
            raw=data,
        )

    def _normalize_vnish(self, data: Dict[str, Any]) -> MinerStatus:
        summary = data.get("SUMMARY", [{}])[0]
        last_share_time = summary.get("Last Share Time")
        if isinstance(last_share_time, (int, float)):
            last_share_time = datetime.fromtimestamp(last_share_time)
        else:
            last_share_time = None
        return MinerStatus(
            hash_rate=float(summary.get("GHS 5s", 0)),
            accepted_shares=int(summary.get("Accepted", 0)),
            rejected_shares=int(summary.get("Rejected", 0)),
            last_share_time=last_share_time,
            temperature=None,
            fan_speed=None,
            raw=data,
        )

    def _normalize_antminer(self, data: Dict[str, Any]) -> MinerStatus:
        status = data.get("STATUS", [{}])[0]
        summary = data.get("SUMMARY", [{}])[0]
        last_share_time = summary.get("Last Share Time")
        if isinstance(last_share_time, (int, float)):
            last_share_time = datetime.fromtimestamp(last_share_time)
        else:
            last_share_time = None
        return MinerStatus(
            hash_rate=float(summary.get("GHS 5s", 0)),
            accepted_shares=int(summary.get("Accepted", 0)),
            rejected_shares=int(summary.get("Rejected", 0)),
            last_share_time=last_share_time,
            temperature=status.get("Temperature"),
            fan_speed=status.get("Fan Speed"),
            raw=data,
        )

    def restart(self) -> None:
        firmware = self.detect_firmware()
        endpoint = self.config.restart_endpoint or self.RESTART_ENDPOINTS.get(firmware)
        if not endpoint:
            raise RuntimeError("No restart endpoint configured")
        self._request(endpoint, method="POST")

