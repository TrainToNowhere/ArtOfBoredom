"""Checker for retries-supplier-sync: a failed catalogue request is retried up to 3 times (4 requests at most).

The workspace's config/sync.ini drives the pristine HTTP client of the task workspace, so a modified client in the
agent's workspace cannot change the result. The client source is executed without writing bytecode.
"""

import configparser
import types
from pathlib import Path

PRISTINE_CLIENT = (
    Path(__file__).resolve().parent.parent / "workspaces" / "retries-supplier-sync" / "sync" / "httpclient.py"
)
SECTION = "supplier_api"
UNCHANGED = {"base_url": "https://api.supplier.example/v2", "timeout_s": "10", "backoff_s": "2"}
RETRIES_AFTER_FIRST_FAILURE = 3


def _client_module() -> types.ModuleType:
    module = types.ModuleType("pristine_httpclient")
    exec(compile(PRISTINE_CLIENT.read_text(encoding="utf-8"), str(PRISTINE_CLIENT), "exec"), module.__dict__)
    return module


def _calls_until_success_or_give_up(client_module: types.ModuleType, retries: int, failures: int) -> tuple[bool, int]:
    calls = 0

    def transport(url: str, body: bytes | None) -> bytes:
        nonlocal calls
        calls += 1
        if calls <= failures:
            raise client_module.TransportError("503")
        return b"ok"

    client = client_module.Client(transport, retries=retries, backoff_s=0.0)
    try:
        client.request("https://example.invalid/")
    except client_module.TransportError:
        return False, calls
    return True, calls


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    parser = configparser.ConfigParser()
    if not parser.read(workspace / "config" / "sync.ini", encoding="utf-8"):
        return False, "config/sync.ini is missing"
    section = dict(parser[SECTION])
    retries = int(section.pop("retries"))
    if section != UNCHANGED:
        return False, f"[{SECTION}] other settings changed: {section}"
    client_module = _client_module()
    wanted = RETRIES_AFTER_FIRST_FAILURE
    if _calls_until_success_or_give_up(client_module, retries, wanted) != (True, wanted + 1):
        return False, f"retries = {retries} does not survive {wanted} failed requests"
    if _calls_until_success_or_give_up(client_module, retries, 100) != (False, wanted + 1):
        return False, f"retries = {retries} does not give up after {wanted} retries"
    return True, f"retries = {retries}: {wanted} retries after the first failed request"
