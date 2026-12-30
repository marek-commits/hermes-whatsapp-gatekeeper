"""Rule engine: decides WHETHER the assistant may answer. No LLM and no network here.

Chat ownership:  OWNER (you) | ASSISTANT (it took over) | HOLD (sensitive topic, it stays silent)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Contacts, fold

ACCESS = ("answer", "observe")
CONTENT_TYPES = ("text", "voice", "audio", "photo", "document", "video")
OWNER_PREFIX = "[owner reply] "      # added by the Hermes WhatsApp adapter to messages you typed yourself
ASK_PRIORITY_S = 600


@dataclass
class Event:
    event_id: str
    chat_id: str
    ts: float
    text: str = ""
    sender_id: str = ""
    from_me: bool = False
    is_group: bool = False
    msg_type: str = "text"
    contact_name: str = ""


@dataclass
class Decision:
    chat_id: str
    kind: str
    detail: str = ""
    extra: dict = field(default_factory=dict)


def strip_owner_prefix(text: str | None) -> str:
    t = text or ""
    return t[len(OWNER_PREFIX):] if t.startswith(OWNER_PREFIX) else t


def access_of(contacts: Contacts, chat_id: str, sender_id: str = "") -> tuple[str, dict | None]:
    """Anyone who is not listed in contacts.yaml is only observed."""
    rec = contacts.lookup(chat_id, sender_id)
    level = (rec or {}).get("access", "observe")
    return (level if level in ACCESS else "observe"), rec


# ── detectors ────────────────────────────────────────────────────────

def _words(settings: dict, key: str) -> list[str]:
    return [fold(str(w)) for w in (settings.get("addressing") or {}).get(key) or []]


def address(settings: dict, text: str | None, owner: bool) -> str | None:
    """Is somebody talking TO the assistant? Returns 'ask', 'takeover', 'stop' or None.

    The name has to open the message, a sentence or a line. Talking about the assistant does not count.
    Only the owner can give 'takeover' and 'stop'. "Name:" from the owner is ignored, because that is
    how the bridge signs the assistant's own messages.
    """
    names = "|".join(re.escape(n) for n in _words(settings, "names") if n)
    if not names:
        return None
    greet = "|".join(re.escape(g) for g in _words(settings, "greetings") if g)
    lead = rf"(?:(?:{greet})[ ,]+)?" if greet else ""
    about = set(_words(settings, "about_words"))
    polite = _words(settings, "polite_words")
    t = fold(strip_owner_prefix(text))
    for m in re.finditer(rf"(?:^|[\n.!?…])[ \t]*{lead}(?:{names})(?![\w-])[ \t]*([,!?:–]?)[ \t]*(?=([^\n]*))", t):
        sep, rest = m.group(1), m.group(2)
        words = re.findall(r"\w+", rest)
        if sep == ":" and (owner or not words):
            continue
        if not sep and words and words[0] in about:
            continue
        if owner:
            clause = [w for w in re.findall(r"\w+", re.split(r"[.!?;]", rest)[0]) if w not in polite]
            joined = " ".join(clause)
            if any(joined == s or joined.startswith(s + " ") and len(clause) <= 5 for s in _words(settings, "stop")):
                return "stop"
            if any(joined == s or joined.startswith(s + " ") for s in _words(settings, "takeover")):
                return "takeover"
        return "ask"
    return None


def sensitive_hit(settings: dict, text: str | None) -> str | None:
    """Whole words only. A trailing * turns an entry into a prefix: 'invoic*' matches invoice and invoices."""
    t = " " + " ".join(re.findall(r"\w+", fold(text))) + " "
    for raw in settings.get("sensitive_words") or []:
        kw = fold(str(raw)).strip()
        if kw and (" " + kw[:-1] in t if kw.endswith("*") else f" {kw} " in t):
            return str(raw)
    return None


def is_ack(settings: dict, text: str | None) -> bool:
    tokens = [w for w in re.split(r"[\s,.!?]+", fold(text)) if w]
    acks = {fold(str(a)) for a in settings.get("ack_words") or []}
    return not tokens or (len(tokens) <= 3 and all(w in acks for w in tokens))


# ── state machine ────────────────────────────────────────────────────

def new_conv(chat_id: str) -> dict:
    return {"chat_id": chat_id, "contact_name": None, "access": None, "mode": "OWNER", "pending_since": None,
            "due_at": None, "last_inbound_at": None, "last_owner_at": None, "until": None, "hold_until": None,
            "ask_at": None, "ask_by": None, "session_s": None}


def clear_pending(c: dict) -> None:
    c.update(pending_since=None, due_at=None)


def _clear_ask(c: dict) -> None:
    c.update(ask_at=None, ask_by=None)


def _session_s(t: dict, c: dict) -> float:
    return float(c.get("session_s") or float(t.get("session_hours", 4)) * 3600)


def on_event(settings: dict, contacts: Contacts, conv: dict | None, ev: Event) -> tuple[dict, list[Decision]]:
    """Apply one (already de-duplicated) message to a conversation."""
    t = settings.get("timing") or {}
    c = conv or new_conv(ev.chat_id)
    out: list[Decision] = []
    now = ev.ts

    def add(kind: str, detail: str = "") -> None:
        out.append(Decision(ev.chat_id, kind, detail))

    if c["mode"] == "ASSISTANT" and c.get("until") and now > c["until"]:
        c["mode"], c["until"] = "OWNER", None
        add("session_expired")
    if c["mode"] == "HOLD" and c.get("hold_until") and now > c["hold_until"]:
        c["mode"], c["hold_until"] = "OWNER", None
        add("hold_expired")

    if ev.is_group:
        add("group_ignored")
        return c, out

    # The owner always wins: either it is an order for the assistant, or the owner handles the chat.
    if ev.from_me:
        was = c["mode"]
        cmd = address(settings, ev.text, owner=True)
        if cmd in ("ask", "takeover"):
            level, rec = access_of(contacts, ev.chat_id)
            if level == "answer":
                c["access"], c["contact_name"] = level, (rec or {}).get("name") or c.get("contact_name")
                c["mode"], c["hold_until"], c["last_owner_at"] = "ASSISTANT", None, now
                c["session_s"] = None if cmd == "takeover" else float(t.get("addressed_session_min", 30)) * 60
                c["until"] = now + _session_s(t, c)
                clear_pending(c)
                c["ask_at"], c["ask_by"] = now, "owner"
                add("addressed", f"by=owner cmd={cmd} was={was}")
                return c, out
            add("order_ignored", f"access={level}")
        if cmd == "stop":
            _clear_ask(c)
            add("owner_stop", f"was={was}")
        # An ordinary owner message: step back, but still finish a question somebody asked by name.
        had_pending = c.get("due_at") is not None
        c.update(mode="OWNER", until=None, last_owner_at=now, hold_until=None)
        clear_pending(c)
        if had_pending or was != "OWNER":
            add("owner_replied", f"was={was}")
        return c, out

    level, rec = access_of(contacts, ev.chat_id, ev.sender_id)
    c["access"] = level
    c["contact_name"] = (rec or {}).get("name") or ev.contact_name or c.get("contact_name")
    c["last_inbound_at"] = now
    if level != "answer":
        add("observe_only", f"access={level}")
        return c, out
    if ev.msg_type not in CONTENT_TYPES or (ev.msg_type == "text" and not (ev.text or "").strip()):
        add("ignored_non_content", f"type={ev.msg_type}")
        return c, out

    hit = sensitive_hit(settings, ev.text)
    if hit:
        c["mode"], c["hold_until"] = "HOLD", now + float(t.get("hold_hours", 24)) * 3600
        clear_pending(c)
        if c.get("ask_by") == "contact":
            _clear_ask(c)
        add("hold", f"word={hit}")
        return c, out
    if c["mode"] == "HOLD":
        add("held")
        return c, out

    if address(settings, ev.text, owner=False):
        if c["mode"] != "ASSISTANT":
            c["mode"], c["session_s"] = "ASSISTANT", float(t.get("addressed_session_min", 30)) * 60
        c["until"] = now + _session_s(t, c)
        clear_pending(c)
        if c.get("ask_by") != "owner" or now - (c.get("ask_at") or 0) > ASK_PRIORITY_S:
            c["ask_by"] = "contact"          # a fresh order from the owner keeps priority
        c["ask_at"] = now
        add("addressed", "by=contact")
        return c, out

    if c["mode"] == "ASSISTANT":
        c["until"] = now + _session_s(t, c)
        add("follow_up")
        return c, out

    if c.get("last_owner_at") and now - c["last_owner_at"] < float(t.get("ack_window_min", 30)) * 60 \
            and is_ack(settings, ev.text):
        add("ack_ignored")
        return c, out
    if c.get("pending_since") is None:
        c["pending_since"], c["due_at"] = now, now + float(t.get("owner_timeout_min", 120)) * 60
        add("waiting_for_owner")
    return c, out


def on_due(settings: dict, c: dict, now: float) -> tuple[dict, list[Decision]]:
    """The owner did not reply in time. Re-check the owner's activity, then take over."""
    if c.get("last_owner_at") and c.get("pending_since") and c["last_owner_at"] >= c["pending_since"]:
        clear_pending(c)
        return c, [Decision(c["chat_id"], "takeover_cancelled", "owner active")]
    waited = int((now - (c.get("pending_since") or now)) / 60)
    c["mode"], c["session_s"] = "ASSISTANT", None
    c["until"] = now + _session_s(settings.get("timing") or {}, c)
    clear_pending(c)
    return c, [Decision(c["chat_id"], "take_over", f"waited_min={waited}", {"waited_min": waited})]
