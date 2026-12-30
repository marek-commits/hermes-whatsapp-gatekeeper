"""Ties the parts together: store the message, let the engine decide, draft, re-check, send, report."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from . import drafter, engine
from .channels import HermesBridge, tell_owner
from .config import Contacts
from .db import DB

log = logging.getLogger("wa_guard")
ASK_MAX_AGE_S = 600      # an unanswered question by name older than this is dropped
REASON = {"owner": "you asked", "contact": "contact addressed the assistant"}


class Service:
    def __init__(self, settings: dict, db: DB, contacts: Contacts, bridge, llm=None, notify=tell_owner):
        self.s, self.db, self.contacts, self.bridge = settings, db, contacts, bridge
        self.llm = llm or (lambda prompt: drafter.complete(settings, prompt))
        self.notify = notify
        self.queue: dict[str, tuple[float, str, bool]] = {}      # chat_id -> (due, reason, addressed)
        self.qlock = threading.Lock()
        self.stop = threading.Event()
        self.last_tick = 0.0
        self.unlisted: set[str] = set()

    def _cfg(self, section: str, key: str, default):
        return (self.s.get(section) or {}).get(key, default)

    def is_live(self) -> bool:
        """Two switches on purpose: mode: live in settings AND the flag file that the plugin reads."""
        flag = self._cfg("paths", "live_flag", "")
        return self.s.get("mode") == "live" and bool(flag) and Path(flag).exists()

    # ── incoming ──
    def ingest(self, ev: engine.Event) -> list[str]:
        level, _ = engine.access_of(self.contacts, ev.chat_id, "" if ev.from_me else ev.sender_id)
        if level != "answer" and not ev.is_group and ev.chat_id not in self.unlisted:
            self.unlisted.add(ev.chat_id)            # helps you fill in contacts.yaml
            log.info("unlisted contact: name=%r id=%s", ev.contact_name if not ev.from_me else "", ev.chat_id)
        keep = ev.text if level == "answer" and not ev.is_group else None     # no text of anybody else is stored
        with self.db.lock:
            if not self.db.add_message(ev.event_id, ev.chat_id, ev.ts, "owner" if ev.from_me else "in", keep):
                return ["duplicate"]
            conv, decisions = engine.on_event(self.s, self.contacts, self.db.get_conv(ev.chat_id), ev)
            self.db.save_conv(conv)
        self._apply(conv, decisions)
        return [d.kind for d in decisions]

    def _apply(self, conv: dict, decisions: list[engine.Decision]) -> None:
        for d in decisions:
            self.db.log_decision(d.chat_id, d.kind, d.detail)
            if d.kind == "addressed":
                self._schedule(d.chat_id, REASON[conv["ask_by"]], self._cfg("timing", "addressed_delay_s", 6), True)
            elif d.kind == "take_over":
                self._schedule(d.chat_id, f"no reply from you for {d.extra['waited_min']} min", 0)
            elif d.kind == "follow_up":
                self._schedule(d.chat_id, "follow-up in a chat the assistant covers",
                               self._cfg("timing", "debounce_s", 60))
            elif d.kind == "hold":
                self.notify(f"🔒 Sensitive topic from {conv.get('contact_name') or 'a contact'} ({d.detail}). "
                            "The assistant stays silent, please reply yourself.")

    def _schedule(self, chat_id: str, reason: str, delay: float, addressed: bool = False) -> None:
        with self.qlock:
            cur = self.queue.get(chat_id)
            if cur and cur[2] and not addressed:
                return                       # a question by name is waiting, do not postpone it
            self.queue[chat_id] = (time.time() + float(delay), reason, addressed)

    # ── background ──
    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        for row in self.db.due(now):
            with self.db.lock:
                conv = self.db.get_conv(row["chat_id"])
                if not conv or conv.get("due_at") is None or conv["due_at"] > now:
                    continue
                conv, decisions = engine.on_due(self.s, conv, now)
                self.db.save_conv(conv)
            self._apply(conv, decisions)
        self.last_tick = now

    def run_queue(self, now: float | None = None) -> None:
        now = now or time.time()
        with self.qlock:
            due = {c: v for c, v in self.queue.items() if v[0] <= now}
            for c in due:
                del self.queue[c]
        for chat_id, (_, reason, addressed) in due.items():
            conv = self.db.get_conv(chat_id) or {}
            if (addressed and not conv.get("ask_at")) or (not addressed and conv.get("mode") != "ASSISTANT"):
                self.db.log_decision(chat_id, "draft_skipped", f"mode={conv.get('mode')}")
                continue
            try:
                self.answer(chat_id, reason)
            except Exception:
                log.exception("answering failed")

    def loop(self) -> None:
        for c in self.db.open_asks(time.time() - ASK_MAX_AGE_S):      # restarted in the middle of a question
            self._schedule(c["chat_id"], REASON.get(c["ask_by"], "addressed"), 0, True)
        last_prune = 0.0
        while not self.stop.wait(5):
            try:
                self.tick()
                self.run_queue()
                if time.time() - last_prune > 86400:
                    self.db.prune(float(self.s.get("retention_days", 14)))
                    last_prune = time.time()
            except Exception:
                log.exception("background loop failed")

    # ── answering ──
    def answer(self, chat_id: str, reason: str) -> dict:
        t0 = time.time()
        conv = self.db.get_conv(chat_id) or engine.new_conv(chat_id)
        ask_at = conv.get("ask_at") if conv.get("ask_at") and t0 - conv["ask_at"] < ASK_MAX_AGE_S else None
        ask_by = conv.get("ask_by") if ask_at else None
        contact = self.contacts.lookup(chat_id)
        msgs = self.db.recent(chat_id, int(self._cfg("llm", "history_messages", 24)))
        order = next((m["text"] for m in reversed(msgs) if m["direction"] == "owner"
                      and engine.address(self.s, m["text"], owner=True)), "") if ask_by == "owner" else ""
        last_in = next((m["text"] for m in reversed(msgs) if m["direction"] == "in"), "")
        prompt = drafter.build_prompt(self.s, conv, contact, msgs,
                                      f"It is {drafter.fmt_time(self.s, t0)}. Reason: {reason}.", ask_by, order)
        try:
            plan, error = drafter.parse_plan(self.llm(prompt)), ""
            if plan is None:                      # models break the JSON now and then, one retry is enough
                log.warning("answer of the model was not valid JSON, trying once more")
                plan = drafter.parse_plan(self.llm(prompt))
        except Exception as e:
            plan, error = None, type(e).__name__
        live = self.is_live()
        sent, outcome = False, "not sent (shadow mode)"
        if plan is None:
            outcome = f"not sent, no usable answer from the model {error}".strip()
        elif live:
            sent, outcome = self._deliver(chat_id, plan, t0, ask_at, ask_by)
        if ask_at:
            with self.db.lock:
                fresh = self.db.get_conv(chat_id)
                if fresh and fresh.get("ask_at") == ask_at:       # nothing newer arrived in the meantime
                    fresh["ask_at"] = fresh["ask_by"] = None
                    if sent and fresh.get("pending_since") and fresh["pending_since"] <= t0:
                        engine.clear_pending(fresh)
                    self.db.save_conv(fresh)
        self.db.log_decision(chat_id, "sent" if sent else "not_sent",
                             f"reason={reason} outcome={outcome} confidence={plan.confidence if plan else '-'}")
        name = (contact or {}).get("name") or conv.get("contact_name") or "unknown contact"
        self.notify(self._report(name, reason, last_in, plan, outcome, live, bool(ask_by)))
        return {"sent": sent, "outcome": outcome, "plan": plan.model_dump() if plan else None}

    def _deliver(self, chat_id: str, plan: drafter.Plan, t0: float, ask_at, ask_by) -> tuple[bool, str]:
        conv = self.db.get_conv(chat_id) or {}
        if ask_at:
            if not conv.get("ask_at"):
                return False, "not sent, stopped"
            if conv["ask_at"] > ask_at:
                return False, "not sent, a newer question arrived"
        elif conv.get("mode") != "ASSISTANT" or (conv.get("last_owner_at") or 0) >= t0:
            return False, "not sent, you took over"
        reply, now = drafter.clean_reply(self.s, plan.reply), time.time()
        if not reply:
            return False, "nothing to say"
        if len(reply) > int(self._cfg("limits", "max_chars_addressed" if ask_at else "max_chars", 800 if ask_at else 500)):
            return False, "not sent, too long"
        if self.db.count_sent(now - 3600) >= int(self._cfg("limits", "per_hour", 12)):
            return False, "not sent, hourly limit"
        window = float(self._cfg("timing", "session_hours", 4)) * 3600
        if ask_by != "owner" and self.db.count_sent(now - window, chat_id) >= int(self._cfg("limits", "per_chat", 6)):
            return False, "not sent, limit for this chat"
        try:
            msg_id = self.bridge.send(chat_id, reply)
        except Exception as e:
            return False, f"sending failed ({type(e).__name__})"
        self.db.add_message(f"out:{msg_id or now}", chat_id, now, "assistant", reply)
        return True, "sent"

    def _report(self, name, reason, last_in, plan, outcome, live, explained) -> str:
        out = [f"{'🟢 LIVE' if live else '🧪 SHADOW'} · {name}", f"Why: {reason}"]
        if last_in:
            out.append(f"💬 {last_in[:200]}")
        if plan:
            reply = drafter.clean_reply(self.s, plan.reply)
            out.append(f"✍️ {reply or '(no reply)'}")
            limit = int(self._cfg("words", "explain" if explained else "max", 80 if explained else 30))
            if len(reply.split()) > limit:
                out.append(f"⚠️ {len(reply.split())} words, limit {limit}")
            out.append(f"🎯 {plan.intent} · confidence {plan.confidence:.1f} (the model's own guess)")
            if plan.needs_owner or plan.owner_note:
                out.append(f"🙋 For you: {plan.owner_note or 'please have a look'}")
        out.append(("✅ " if outcome == "sent" else "⏸ ") + outcome)
        return "\n".join(out)


def from_settings(settings: dict) -> Service:
    p = settings.get("paths") or {}
    return Service(settings, DB(p.get("db", "/data/guard.sqlite")), Contacts(p.get("contacts", "/guard3/contacts.yaml")),
                   HermesBridge(settings))
