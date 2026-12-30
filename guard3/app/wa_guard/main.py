"""HTTP entry point. Listens on 127.0.0.1 only.

POST /ingest   a WhatsApp message from the Hermes plugin (header X-Guard-Token)
GET  /health   status, no message content
GET  /report   counts of decisions, no message content
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .config import VERSION, load_settings
from .engine import Event
from .service import from_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
S = load_settings(os.environ.get("GUARD_SETTINGS", "/guard3/settings.yaml"))
svc = from_settings(S)


class IngestEvent(BaseModel):
    event_id: str = ""
    chat_id: str
    ts: float = Field(default_factory=time.time)
    text: str = ""
    sender_id: str = ""
    from_me: bool = False
    is_group: bool = False
    msg_type: str = "text"
    contact_name: str = ""


def _authorized(token: str) -> bool:
    try:
        want = Path((S.get("paths") or {}).get("token", "/guard3/ingest.token")).read_text().strip()
    except OSError:
        return False
    return bool(want) and hmac.compare_digest(want.encode(), token.encode())


@asynccontextmanager
async def lifespan(_app):
    threading.Thread(target=svc.loop, daemon=True, name="wa-guard").start()
    logging.getLogger("wa_guard").info("Guard %s started, mode=%s, contacts=%s", VERSION, S["mode"], svc.contacts.count())
    yield
    svc.stop.set()


app = FastAPI(title="whatsapp-guard", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/ingest")
def ingest(ev: IngestEvent, x_guard_token: str = Header(default="")):
    if not _authorized(x_guard_token):
        raise HTTPException(status_code=401, detail="bad token")
    ev.event_id = ev.event_id or "h:" + hashlib.sha256(f"{ev.chat_id}|{ev.ts:.0f}|{ev.text}".encode()).hexdigest()[:24]
    return {"ok": True, "decisions": svc.ingest(Event(**ev.model_dump()))}


@app.get("/health")
def health():
    age = round(time.time() - svc.last_tick) if svc.last_tick else None
    return {"ok": age is not None and age < 300, "version": VERSION, "mode": S["mode"], "live": svc.is_live(),
            "bridge": svc.bridge.health(), "contacts": svc.contacts.count(), "worker_age_s": age,
            "queue": len(svc.queue)}


@app.get("/report")
def report(hours: float = 24):
    return svc.db.report(time.time() - hours * 3600)
