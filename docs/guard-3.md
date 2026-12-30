# Guard 3: design and lessons learned

> **Status (December 2026):** the design has been running live on the maintainer's own
> deployment since 17 December 2026, with a small allowlist of contacts. A cleaned-up,
> configurable version of the code is in [`guard3/`](../guard3) as a beta. To install it,
> see the [README](../README.md). The calendar agent described below is not part of it.

## Why a rewrite

In 2.4.x the rules live inside a Hermes plugin and a cron watchdog, while the agent itself still
answers on WhatsApp with its own session and tools. Every new rule had to be added in several
places. Guard 3 separates the two questions:

- **Whether** the assistant may answer is decided by plain code with fixed rules.
- **What** it says is written by the LLM. It may also decide to say nothing.

## How it works

```mermaid
flowchart LR
    W[WhatsApp bridge] --> T[Hermes plugin<br/>copies each event]
    T --> E[Rule engine<br/>no LLM]
    E -->|may answer| D[Draft<br/>LLM without tools]
    D --> P[Pre-send checks]
    P -->|pass| W
    P --> N[One owner channel<br/>Telegram]
    E -->|sensitive topic| N
```

- A small sidecar (FastAPI and SQLite) runs next to the gateway and listens on localhost only.
- The LLM is called through the Hermes API server **with every toolset switched off**. It returns a
  JSON plan that is validated before anything is sent.
- One flag file switches the new guard on. Removing it returns control to the 2.4.x plugin without
  a restart.

## When the assistant answers

| Situation | Result |
|---|---|
| Owner writes "Assistant, explain this to him" | Answers in about 15 seconds, then handles follow-ups for 30 minutes |
| Owner writes "Assistant, take over" | Owns the chat for 4 hours |
| Owner writes "Assistant, stop" | Goes silent at once, even if a reply is being drafted |
| Owner writes anything else | Steps back; the chat belongs to the owner |
| Contact addresses the assistant by name | Answers in about 15 seconds |
| Owner has not replied for 120 minutes | Takes the chat over |
| Sensitive topic (health, money, legal) | Stays silent for 24 hours and alerts the owner |
| Group chat, or a contact outside the allowlist | Never answers |

"Addressed" means the name opens a message, a sentence or a line. Talking *about* the assistant
does not trigger it. Only the owner can give orders; a contact can only ask.

## Checks before sending

1. Has the owner written in the meantime? Then nothing is sent, unless someone addressed the
   assistant directly.
2. Rate limits per hour and per conversation.
3. A hard limit on characters. The word limit is softer: a longer reply is sent and flagged.

## What the assistant must not do

- Speak as the owner. It refers to the owner in the third person and confirms only what the owner
  wrote in that chat.
- Reveal private notes or the content of other chats.
- Read the calendar itself. On the original deployment, a second agent answers availability questions according to the contact's
  permissions, and code then trims the offered slots to working hours.

The first two rules are prompt instructions, so treat them as guidance rather than guarantees. The
calendar permissions and slot trimming are enforced in code.

## What we learned

- **A model's confidence score is not a control.** It is the model's own estimate. We show it to
  the owner, but it does not decide whether a message is sent.
- **Models miss hard limits.** Working hours in the prompt were not enough: the model kept offering
  later slots until code trimmed them.
- **Run in shadow mode first.** The new guard ran beside the old one and only reported what it would
  have done. That exposed wrong decisions before any contact saw them.
- **Use one notification channel.** Two bots reporting the same event teach the owner to ignore both.
- **An empty tool list may not mean no tools.** Plugin toolsets were on by default and had to be
  disabled separately. Check with a real call.
- **Keyword filters need word boundaries that fit the language.** Prefix matching in an inflected
  language also catches unrelated words.

## Known limits

- Messages that arrive while the sidecar is down are not picked up later.
- The original runs on one deployment, in one language, with a handful of contacts.

## Next

Calendar questions, approval buttons and automatic recovery after a Hermes update are not in the public
version yet. Ideas and objections are welcome in the issues.
