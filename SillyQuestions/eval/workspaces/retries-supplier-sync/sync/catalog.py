"""Nightly import of the supplier catalogue."""

import configparser
from pathlib import Path

from sync.httpclient import Client, Transport

CONFIG = Path(__file__).resolve().parent.parent / "config" / "sync.ini"


def settings(path: Path = CONFIG) -> configparser.SectionProxy:
    parser = configparser.ConfigParser()
    if not parser.read(path, encoding="utf-8"):
        raise FileNotFoundError(path)
    return parser["supplier_api"]


def fetch_catalog(transport: Transport, path: Path = CONFIG) -> list[str]:
    """Article numbers of the supplier catalogue, one per line of the API response."""
    section = settings(path)
    client = Client(transport, retries=section.getint("retries"), backoff_s=section.getfloat("backoff_s"))
    body = client.request(f"{section['base_url']}/catalog")
    return body.decode("utf-8").splitlines()
