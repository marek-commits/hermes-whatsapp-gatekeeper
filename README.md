# WhatsApp assistant for Hermes Agent

**An assistant that covers your WhatsApp when you cannot, and stays out of the way when you can.**

For people who run [Hermes Agent](https://github.com/NousResearch/hermes-agent) with WhatsApp and do not want an
AI that answers every message within seconds, talks forever, or speaks in their name.

- **You come first.** The assistant waits (2 hours by default). As soon as you reply, it steps back.
- **It listens for its name.** You or your contact can bring it into the chat: "Nova, explain it to him".
- **It answers only the people you list.** Groups and everybody else are never answered.
- **It knows when to be quiet.** Money, health and legal topics are left to you.
- **You see everything.** Every reply is reported to you on Telegram.

## What it looks like

You are chatting with a friend. The assistant is called Nova.

> **Sam:** What is a context window, by the way?<br>
> **You:** Nova, explain it to him<br>
> **Nova:** It is how much text an AI can keep in mind at once, like a desk with limited space. When it is full,
> the oldest pages fall off.<br>
> **Sam:** So long chats make it forget?<br>
> **Nova:** Yes. Start a new chat for a new topic.<br>
> **You:** Nova, stop

| Situation | What the assistant does |
|---|---|
| You write "Nova, explain it to him" | Answers in about 15 seconds, then handles follow-ups for 30 minutes |
| You write "Nova, take over" | Covers the chat for 4 hours |
| You write "Nova, stop" | Silent at once |
| You write anything else | Steps back, the chat is yours |
| Your contact writes "Nova, …?" | Answers in about 15 seconds |
| You have not replied for 2 hours | Takes over and tells you |
| A sensitive word comes up | Stays silent for 24 hours or until you write, and alerts you |

Names, times, trigger words and language are settings.

## Two versions

| | **Guard 3** (beta) | **2.4** |
|---|---|---|
| Best for | the behaviour described on this page | one plugin and a cron job, no extra container |
| How it works | a small service decides, an LLM without tools writes | plugin rules around the normal Hermes agent |
| Folder | [`guard3/`](guard3), [`plugins/whatsapp_guard3`](plugins/whatsapp_guard3) | [`docs/v2.4.md`](docs/v2.4.md) |

**How mature is Guard 3?** The design has been in daily use on the maintainer's own WhatsApp since 17 December 2026.
The code here is a cleaned-up, configurable version of it. It has automated tests, and the service was tried against
a real Hermes 1.1.2 and WhatsApp. The public plugin has not run in a live gateway yet, and nobody has used this
version daily. Start in shadow mode, as described below, and please report what does not work.

## Install Guard 3

You need Hermes in Docker with WhatsApp connected in **bot** mode, Docker Compose, and a Telegram bot for the reports.

### 1. Prepare Hermes

In the `.env` of the Hermes profile that runs WhatsApp:

```bash
WHATSAPP_MODE=bot
WHATSAPP_FORWARD_OWNER_MESSAGES=true   # lets the guard see what you type on your phone
```

The second line is essential. Without it the assistant cannot know that you have already replied.

### 2. Add the plugin and the settings

```bash
git clone https://github.com/marek-commits/hermes-whatsapp-gatekeeper.git
cd hermes-whatsapp-gatekeeper

export HERMES_HOME=~/.hermes                       # your Hermes folder on this machine
export GUARD3_DIR=$HERMES_HOME/whatsapp/guard3
mkdir -p "$GUARD3_DIR" "$HERMES_HOME/plugins"
cp -r plugins/whatsapp_guard3 "$HERMES_HOME/plugins/"
cp guard3/config/settings.example.yaml "$GUARD3_DIR/settings.yaml"
cp guard3/config/contacts.example.yaml "$GUARD3_DIR/contacts.yaml"
head -c 32 /dev/urandom | base64 > "$GUARD3_DIR/ingest.token"
chmod 600 "$GUARD3_DIR/ingest.token"
```

Add `whatsapp_guard3` to `plugins.enabled` in the `config.yaml` of the same profile and restart the gateway.
If you use several profiles, read [docs/multiplex-profiles.md](docs/multiplex-profiles.md) first: each profile has
its own `plugins` folder.

### 3. Choose the model

The guard works with any OpenAI-compatible endpoint. Set `llm.base_url` and `llm.model` in `settings.yaml`.

- **Directly to your model provider (simplest).** The model gets text and nothing else, so it has no tools to misuse.
- **Through the Hermes API server**, if you want the persona of a Hermes profile. Set `API_SERVER_KEY` in that profile
  and **switch its tools off for the API**, otherwise a WhatsApp contact is talking to an agent with your tools:

  ```yaml
  platform_toolsets:
    api_server: []
  known_plugin_toolsets:
    api_server: [name_of_each_plugin_toolset]   # plugin toolsets are on by default
  ```

  This affects everything that uses the API server of that profile, so a separate profile is a good idea.

### 4. Start it in shadow mode

```bash
cd guard3
cp .env.example .env && chmod 600 .env      # fill in the keys, the container name and the folders
mkdir -p data                               # must belong to the user set as PUID in .env
docker compose up -d --build
docker exec "$(sed -n 's/^HERMES_CONTAINER=//p' .env)" curl -s http://127.0.0.1:8095/health
```

You want to see `"ok": true`, `"mode": "shadow"` and a connected bridge.

In `settings.yaml` set the assistant's name (in `assistant` **and** in `addressing.names`), your name and time zone,
and translate the word lists if you do not chat in English. Then run `docker compose restart`.

**Finding a contact's ID.** Let the person write to you and look at `docker compose logs guard3`. Unlisted contacts are
printed as `unlisted contact: name=… id=…`. Copy the ID to `contacts.yaml`. Changes to that file apply immediately.

> **Shadow mode changes nothing about your current setup.** The guard only reports what it *would* do. If the Hermes
> agent answers your contacts today, it keeps doing so until you go live.

### 5. Go live

Watch the reports for a few days. When you agree with them:

1. Turn off version 2.4 if you use it (the `whatsapp_guard` plugin and its watchdog job), so they do not both act.
2. Set `mode: live` in `settings.yaml` and run `docker compose restart`.
3. `touch "$GUARD3_DIR/live"`. From now on the Hermes agent no longer answers on WhatsApp, only the guard does.

**Changed your mind?** Delete the `live` file. The guard stops sending at once, without a restart. WhatsApp messages
then go to the Hermes agent again, so turn 2.4 back on if you relied on it.

## Good to know

- **Write "Nova, …" with a comma, not a colon,** if your bridge signs replies with `Nova: `. Hermes takes a message
  that starts like that for the assistant's own and drops it.
- **After the Hermes container is re-created** (for example by an update), run
  `docker compose up -d --force-recreate` in `guard3/`. The two share a network.
- **If the guard is down while live, nobody is answered,** and the missed messages are not picked up later.
- **Confidence in the reports is the model's own guess.** It does not decide whether a message is sent.
- **Cost:** one short model call per reply, sometimes two. Messages that need no reply from the assistant cost nothing.
- **Tell people.** The assistant introduces itself in its first message. Your contacts should know they are talking
  to an AI, and in some countries the law requires it.
- WhatsApp does not officially support bots on personal accounts connected this way. Use it at your own risk.

## Privacy and safety

- Texts are stored only for the contacts you list, on your machine, and are erased after 14 days.
- Chat texts and your private notes about a contact are sent to the model you choose.
- Rules about *whether* to answer, the contact list and the limits are enforced in code. Rules about *what* to say
  (third person, no private notes) are instructions to the model. They work well but are not a guarantee, so keep
  real secrets out of the notes.
- A contact can ask, but only you can give orders.
- Nothing listens on a public port. Found a security problem? See [SECURITY.md](SECURITY.md).

## More

- [How Guard 3 is designed and what we learned](docs/guard-3.md)
- [Version 2.4: features and installation](docs/v2.4.md)
- [Running WhatsApp under its own Hermes profile](docs/multiplex-profiles.md)

Not included yet: answering questions about your calendar, buttons to approve a reply before it is sent, and automatic
recovery after a Hermes update. Tell us in the [issues](https://github.com/marek-commits/hermes-whatsapp-gatekeeper/issues)
what you would use first.

## Co-creators

Started by [@marek-commits](https://github.com/marek-commits). The next name here can be yours: if you are solving a
similar problem and would like to build this together, [see how to join](CONTRIBUTING.md#become-a-co-creator).

This is an independent project, not affiliated with Nous Research. [MIT License](LICENSE).
