"""Settings and contacts. Contacts are re-read whenever the file changes, no restart needed."""
from __future__ import annotations

import logging
import re
import unicodedata
from pathlib import Path

import yaml

VERSION = "3.0.0-beta.1"
log = logging.getLogger("wa_guard.config")


def load_settings(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        s = yaml.safe_load(f) or {}
    if s.get("mode") not in ("shadow", "live"):
        log.warning("unknown mode %r, using shadow", s.get("mode"))
        s["mode"] = "shadow"
    return s


def fold(text: str | None) -> str:
    """Lower case without accents, so 'Mája' and 'maja' compare equal."""
    t = unicodedata.normalize("NFKD", text or "").lower()
    return "".join(c for c in t if not unicodedata.combining(c))


def digits(jid: str | None) -> str:
    """Local part of a WhatsApp ID or phone number, digits only."""
    return re.sub(r"\D", "", str(jid or "").split("@")[0].split(":")[0])


class Contacts:
    """contacts.yaml, indexed by every ID of a contact. A broken file means nobody is answered."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._mtime: float | None = None
        self._people: list[dict] = []
        self._by_id: dict[str, dict] = {}

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
            if mtime == self._mtime:
                return
            people = (yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}).get("contacts") or []
            by_id = {digits(i): p for p in people for i in p.get("ids") or [] if digits(i)}
        except FileNotFoundError:
            self._people, self._by_id, self._mtime = [], {}, None
            return
        except Exception as e:
            log.error("contacts file is not valid (%s), nobody will be answered", type(e).__name__)
            self._people, self._by_id, self._mtime = [], {}, None
            return
        self._people, self._by_id, self._mtime = people, by_id, mtime

    def lookup(self, *ids: str) -> dict | None:
        self._reload()
        return next((self._by_id[digits(i)] for i in ids if digits(i) in self._by_id), None)

    def count(self) -> int:
        self._reload()
        return len(self._people)
