"""Delivers shop events to the webhook endpoints our partners registered."""

import configparser
import json
from pathlib import Path

from relay.httpclient import Client, Transport

CONFIG = Path(__file__).resolve().parent.parent / "config" / "relay.ini"


def settings(path: Path = CONFIG) -> configparser.SectionProxy:
    parser = configparser.ConfigParser()
    if not parser.read(path, encoding="utf-8"):
        raise FileNotFoundError(path)
    return parser["delivery"]


def deliver(transport: Transport, endpoint: str, event: dict[str, object], path: Path = CONFIG) -> bytes:
    """POST one event as JSON to a partner endpoint; raises when the payload is too large or delivery fails."""
    section = settings(path)
    body = json.dumps(event, separators=(",", ":")).encode("utf-8")
    if len(body) > section.getint("max_payload_kb") * 1024:
        raise ValueError(f"event too large for {endpoint}")
    client = Client(transport, retries=section.getint("retries"), backoff_s=section.getfloat("backoff_s"))
    return client.request(endpoint, body)
