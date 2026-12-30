"""whatsapp_guard3: hands WhatsApp messages over to the Guard 3 service.

Shadow (default): every message is copied to the service and Hermes carries on exactly as before.
Live (the file `live` exists in the guard directory): messages are copied and the Hermes agent is NOT
started for WhatsApp. If the service is down, nobody gets an answer, which is the safe direction to fail.

The flag is read for every message, so switching needs no gateway restart.
Guard directory: $GUARD3_DIR, or $HERMES_HOME/whatsapp/guard3, or ~/.hermes/whatsapp/guard3
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
URL = os.environ.get("GUARD3_URL", "http://127.0.0.1:8095/ingest")


def _resolve_dir() -> Path:
    if os.environ.get("GUARD3_DIR"):
        return Path(os.environ["GUARD3_DIR"])
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes") / "whatsapp" / "guard3"


GUARD_DIR = _resolve_dir()       # fixed at load time, a profile switch at run time must not move it


def _value(x: Any) -> str:
    return str(getattr(x, "value", x) or "")


def _is_whatsapp(source: Any) -> bool:
    chat = str(getattr(source, "chat_id", "") or "")
    return "whatsapp" in _value(getattr(source, "platform", None)).lower() \
        or chat.endswith(("@s.whatsapp.net", "@lid", "@g.us"))


def _payload(event: Any, source: Any) -> dict:
    chat = str(getattr(source, "chat_id", "") or "")
    return {
        "event_id": str(getattr(event, "message_id", None) or getattr(source, "message_id", None) or ""),
        "chat_id": chat,
        "ts": time.time(),
        "text": str(getattr(event, "text", "") or "")[:4000],
        "sender_id": str(getattr(source, "user_id_alt", None) or getattr(source, "user_id", None) or ""),
        "from_me": bool((getattr(event, "metadata", None) or {}).get("whatsapp_from_owner")),
        "is_group": chat.endswith("@g.us") or getattr(source, "chat_type", "dm") == "group",
        "msg_type": _value(getattr(event, "message_type", None)) or "text",
        "contact_name": str(getattr(source, "user_name", "") or ""),
    }


def _post(payload: dict) -> None:
    try:
        token = (GUARD_DIR / "ingest.token").read_text(encoding="utf-8").strip()
        req = urllib.request.Request(URL, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Guard-Token": token})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        logger.warning("whatsapp_guard3: message not delivered to the guard service (%s)", type(e).__name__)


def _on_message(event: Any, gateway: Any = None, **_kwargs: Any) -> dict | None:
    source = getattr(event, "source", None)
    if source is None or not _is_whatsapp(source):
        return None
    try:
        threading.Thread(target=_post, args=(_payload(event, source),), daemon=True, name="guard3").start()
    except Exception as e:
        logger.warning("whatsapp_guard3: could not hand the message over (%s)", type(e).__name__)
    if (GUARD_DIR / "live").exists():
        return {"action": "skip", "reason": "handled by whatsapp_guard3"}
    return None


def register(ctx: Any) -> None:
    ctx.register_hook("pre_gateway_dispatch", _on_message)
    logger.info("whatsapp_guard3 registered, live=%s", (GUARD_DIR / "live").exists())
