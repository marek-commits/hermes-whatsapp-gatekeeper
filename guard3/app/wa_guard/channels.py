"""Outside world: the Hermes WhatsApp bridge and Telegram messages to the owner."""
from __future__ import annotations

import json
import logging
import os
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("wa_guard.channels")


class HermesBridge:
    """Sends through the bridge that Hermes already runs. Port and token are read from the profile home."""

    def __init__(self, settings: dict):
        cfg = settings.get("bridge") or {}
        self.home = Path(cfg.get("profile_home", "/hermes"))
        self.port = cfg.get("port")
        self.session = Path(cfg["session_dir"]) if cfg.get("session_dir") else None

    def _url(self, path: str) -> str:
        port = self.port
        if not port:
            try:
                port = (self.home / "platforms/whatsapp/bridge_port").read_text().strip()
            except OSError:
                port = 3000
        return f"http://127.0.0.1:{port}{path}"

    def _token(self) -> str:
        places = [self.session] if self.session else [self.home / "whatsapp/session",
                                                      self.home / "platforms/whatsapp/session"]
        for p in places:
            try:
                return (p / ".bridge-token").read_text(encoding="utf-8-sig").strip()
            except OSError:
                continue
        raise RuntimeError("bridge token not found, check bridge.profile_home")

    def _call(self, path: str, body: dict | None, timeout: float) -> dict:
        req = urllib.request.Request(self._url(path), method="POST" if body else "GET",
                                     data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": f"Bearer {self._token()}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    def health(self) -> dict:
        try:
            status = self._call("/health", None, 3).get("status")
            return {"ok": status == "connected", "status": status}
        except Exception as e:
            return {"ok": False, "status": type(e).__name__}

    def send(self, chat_id: str, text: str) -> str:
        d = self._call("/send", {"chatId": chat_id, "message": text}, 30)
        if not d.get("success"):
            raise RuntimeError("bridge refused the message")
        return str(d.get("messageId") or "")


def tell_owner(text: str) -> bool:
    token = os.environ.get("GUARD_TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("GUARD_TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        log.info("no Telegram configured, message to the owner was not sent")
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15) as r:
            return bool(json.load(r).get("ok"))
    except Exception as e:       # never log the URL, it contains the token
        log.warning("Telegram message failed: %s", type(e).__name__)
        return False
