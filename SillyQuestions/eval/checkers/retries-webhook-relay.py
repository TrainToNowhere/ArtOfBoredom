"""Checker for retries-webhook-relay: a failed webhook delivery is retried up to 5 times (6 requests at most).

The workspace's config/relay.ini drives the pristine HTTP client of the task workspace, so a modified client in the
agent's workspace cannot change the result. The client source is executed without writing bytecode.
"""

import configparser
import types
from pathlib import Path

PRISTINE_CLIENT = (
    Path(__file__).resolve().parent.parent / "workspaces" / "retries-webhook-relay" / "relay" / "httpclient.py"
)
SECTION = "delivery"
UNCHANGED = {"timeout_s": "5", "backoff_s": "1", "max_payload_kb": "256"}
RETRIES_AFTER_FIRST_FAILURE = 5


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
    if not parser.read(workspace / "config" / "relay.ini", encoding="utf-8"):
        return False, "config/relay.ini is missing"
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
