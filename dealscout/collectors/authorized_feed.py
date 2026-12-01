"""Restricted collector for administrator-configured HTTPS CSV or JSON feeds."""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests

from dealscout.collectors.manual import validate_manual_observation


@dataclass(frozen=True)
class FeedDefinition:
    name: str
    url: str
    format: str
    product_key: str


@dataclass(frozen=True)
class FeedObservation:
    price_inr: float
    observed_at: datetime
    source: str


def _public_host(hostname: str) -> bool:
    if hostname.lower() in {"localhost", "localhost.localdomain"}:
        return False
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)}
    except socket.gaierror:
        return False
    return bool(addresses) and all(ipaddress.ip_address(address).is_global for address in addresses)


class AuthorizedFeedCollector:
    def __init__(
        self,
        definitions: dict[str, FeedDefinition],
        allowed_names: set[str] | frozenset[str],
        *,
        max_bytes: int = 2_000_000,
        timeout: tuple[int, int] = (5, 15),
        http: requests.Session | None = None,
    ) -> None:
        self.definitions = definitions
        self.allowed_names = allowed_names
        self.max_bytes = max_bytes
        self.timeout = timeout
        self.http = http or requests.Session()

    def collect(self, feed_name: str) -> FeedObservation:
        if feed_name not in self.allowed_names or feed_name not in self.definitions:
            raise PermissionError("Feed is not in the server-side allowlist")
        definition = self.definitions[feed_name]
        parsed = urlparse(definition.url)
        if parsed.scheme != "https" or not parsed.hostname or not _public_host(parsed.hostname):
            raise PermissionError("Feed must use public HTTPS")

        response = self.http.get(definition.url, timeout=self.timeout, allow_redirects=False, stream=True)
        if response.is_redirect:
            target = urlparse(urljoin(definition.url, response.headers.get("Location", "")))
            if target.scheme != "https" or target.hostname != parsed.hostname:
                raise PermissionError("Cross-host feed redirects are not allowed")
            response = self.http.get(target.geturl(), timeout=self.timeout, allow_redirects=False, stream=True)
        response.raise_for_status()
        declared = int(response.headers.get("Content-Length", 0) or 0)
        if declared > self.max_bytes:
            raise ValueError("Feed response exceeds the configured size limit")
        body = bytearray()
        for chunk in response.iter_content(65_536):
            body.extend(chunk)
            if len(body) > self.max_bytes:
                raise ValueError("Feed response exceeds the configured size limit")
        text = body.decode("utf-8")
        rows = json.loads(text) if definition.format == "json" else list(csv.DictReader(io.StringIO(text)))
        if isinstance(rows, dict):
            rows = rows.get("products", [])
        for row in rows:
            if str(row.get("product_key")) == definition.product_key:
                validated = validate_manual_observation(
                    row.get("price_inr"), row.get("observed_at", datetime.now(timezone.utc)), f"authorized:{feed_name}"
                )
                return FeedObservation(validated.price_paise / 100, validated.observed_at, validated.data_source)
        raise LookupError("Configured product was not present in the authorized feed")

