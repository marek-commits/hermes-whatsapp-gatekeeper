# Contributing

**Co-creators and ideas are welcome.** This project started as one person's WhatsApp assistant, and it gets better
when other Hermes users bring their own situations to it. You do not have to write code to help.

## Ways to help

- **Share an idea or ask a question.** Open an [issue](https://github.com/marek-commits/hermes-whatsapp-gatekeeper/issues)
  and describe the situation: what happened in the chat, and what you would like the assistant to do.
- **Try the Guard 3 beta** in shadow mode and tell us what was unclear or did not work, above all in the install steps.
- **Translate the word lists** in `guard3/config/settings.example.yaml` into your language.
- **Send a pull request** for a bug, the documentation or a feature.
- **Become a co-creator.** See below.

## Become a co-creator

Are you solving a similar problem? I would love to build this together with someone who wants to join in. Open an issue,
tell me what you are working on and which part interests you. It does not have to be code.

What you get: your name in the [README](README.md#co-creators), and the good feeling of having made something useful.
There is no pay and no obligation. I add your name, or a nickname, only if you want it there.

Please remove names, phone numbers, WhatsApp IDs, tokens and private messages from everything you post. Report security
problems privately, as described in [SECURITY.md](SECURITY.md).

## Pull requests

- For anything bigger than a small fix, open an issue first so we can agree on the approach.
- Keep changes that affect security small and well explained. This code stands between strangers and an AI agent.
- Rules about *whether* the assistant may answer belong in code, not in a prompt.
- Prefer plain, explicit code, and add or update tests when you change behaviour.

## Running tests locally

```bash
pip install -r requirements-dev.txt
pytest
```

Tests run against a throwaway `HERMES_HOME` sandbox (see `tests/conftest.py`) — no network, LLM, or Telegram calls, and nothing touches real WhatsApp state. CI runs the same suite on every push and PR (`.github/workflows/tests.yml`), alongside the existing gitleaks secret scan.
