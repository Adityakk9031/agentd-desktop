# agentd

**An open-source AI agent for your own computer.** Bring your own model and key. Tell it what to do, by typing or by talking, and it works on your files, runs commands, uses the web and your own browser, works inside your desktop apps, and connects to apps like Notion and Todoist. It asks before it changes anything.

A desktop app for Windows, and a command line and local API wherever Python runs. No account, no login, no subscription to us: you pay only your AI provider, and everything stays on your computer.

> **Version 1.0.0.** Windows is fully supported. macOS and Linux run from source, without control of desktop apps and the features built on it; there is no installer for them yet.

---

## What it can do

| | |
| --- | --- |
| **Work on your computer** | List, read, search, create and edit files; run commands; open files and apps. |
| **Work with documents** | Read PDF, Word, Excel and PowerPoint files, photos and scans. Make PDF, Word and Excel files, with working formulas. No Office needed. See [Documents](#documents). |
| **Use any desktop app** | Notepad, Excel, Paint, Settings, any Windows program. It reads the window as a list of buttons and boxes and clicks and types like a person. For apps with nothing to read (canvases, games, remote desktops) it works from screenshots with a position grid, and can zoom in before small clicks. An orange frame shows which window it is using. |
| **Talk to it from any app** | Press **Ctrl + Shift + Space** and a small bar opens over whatever you are doing. Speak or type. Your speech is turned into text on your own computer, and answers can be read aloud. |
| **Go hands-free** | Say **“Hey agentd, open YouTube”** and the bar opens by itself, does it and answers aloud. Its questions are spoken too: just answer “yes” or “no”. Windows only, and off until you turn it on. |
| **Change your mind mid-task** | Say or type "no, call it plan.txt" while it works. It drops the step it was on and carries on from what you said. (An agent team can only be stopped.) |
| **Take the computer back** | Use your mouse or keyboard and it waits until you are done. Press **Esc** twice and it stops. |
| **Do simple things at once** | "Open Notepad", "scroll down", "volume up", "pause the music", "next tab", and from the bar "close this tab", "close Notepad" or "search YouTube for lofi music": done on the spot, without using the AI, so they cost nothing. Some apps that are not installed, such as Spotify, open as their website. |
| **Use the web** | Search the web and read pages. For everything else it uses **your own Edge or Chrome** (Windows), where you are already signed in: it opens a new tab, reads the page and clicks and types like a person. No extension needed. Unattended automations use a separate browser that is signed in nowhere. It warns you about look-alike sites such as `amaz0n.com`. |
| **Ask before acting** | Three levels, changeable mid-task: **Ask before acting** (a card with Allow once / Allow for this task / Deny), **Approve routine actions** (a second AI check approves everyday actions and asks you about the rest), and **Full access**. |
| **Never pay, send or type secrets on its own** | Buttons that pay or place an order always ask, at every level. Before it sends or posts something in your browser or an app, it asks and shows what. It never types passwords, card numbers or one-time codes; it hands those to you. |
| **Sign in without seeing passwords** | Save a website's login once under **Website passwords**. The agent can sign in with it but never sees it, and only on that website. |
| **Work as a team** | **Agents** mode: a supervisor splits the task, several agents work at the same time, and a lead writes the answer. You watch each one live. |
| **Work by itself, and tell you** | **Automations** run at a time, again and again, or when something happens, such as a new file in a folder. They tell you with a notification, and on your phone if you want. Ten are ready to use. See [Automations](#automations). |
| **Remind you, for free** | "Remind me tomorrow at 9 to call Raju", "set a timer for ten minutes": typed or spoken, understood without the AI. |
| **Show what it costs** | Under each answer you see the tokens the AI used. Automations stop for the day at a limit you choose. |
| **Remember you** | It keeps notes about you, and before each task it looks up the notes and past conversations that match. Ask it to search or forget; forgetting also deletes the saved conversations that mention it. It works in Hindi too. Anything that looks like a password or key is never saved. |
| **Learn your tasks** | **Skills** are instruction files (`SKILL.md`) the agent loads when a task fits. After a task with several steps, press **Save as skill** and it writes one from what it really did. Included: online shopping, web research, desktop apps. |
| **Keep its place in long tasks** | Every step is kept in a task journal (files, browser, desktop, services, and what each touched), so follow-ups know what was done. In long tasks old results are cleared to save space, and facts it needs are kept as task notes. |
| **Use your apps** | Connect Notion, Canva, Todoist, Dropbox, Airtable, ClickUp, Linear or Jira by signing in once in your browser; Gmail, Google Calendar and more work through a Zapier account. Any other [MCP](https://modelcontextprotocol.io) server can be added too. See [Connecting apps](#connecting-apps). |
| **Answer from your chats** | Message it from **Telegram, Discord or Slack**. Its questions arrive as Approve / Reject buttons, and automations can report there. A bot obeys only the accounts you link to it. |

## Talking to it

Open **Voice** in the menu and choose a speech model. It is downloaded once and then runs on your computer; the sound is never saved or sent anywhere, only the text goes to the AI you chose.

| Speech model | Download | Good for |
| --- | --- | --- |
| Quick, for English | 78 MB | Commands and requests in English, also with an Indian accent; Hindi rarely works with it; about 2 to 4 seconds a phrase on a 2-core laptop |
| For Hindi and strong accents | 250 MB | Whole Hindi sentences and other languages; about 5 to 8 seconds a phrase on the same laptop |

agentd listens for English and Hindi. For another language, choose it under **Language you speak**.

In the desktop app, **Ctrl + Shift + Space** opens the bar over any app. If another program already uses those keys, set the Windows environment variable `AGENTD_SHORTCUT`, for example to `Control+Alt+Space`. The bar does not appear in screenshots or screen sharing.

### What helps it understand you

- **It knows what to expect.** The speech model is told agentd's commands, well-known sites and the names of the apps on your computer.
- **It goes by the sound.** "Open Spotty Pie" opens Spotify and "next step" means next tab, but only when one name is clearly the closest. A longer request with a wrong word in it goes to the AI, which usually works out what you meant.
- **Answer as you would a person**: "yes", "okay", "haan", "no", "nahi", or "always" for the rest of the task. "Stop", "please stop", "ruko" and "bas karo" end what it is doing.
- **Before it sends, posts or deletes something, "yes" is not enough**: say "send it" or "allow it", so that someone else's yes in the room cannot do it.
- **Short Hindi commands** such as "gaana band karo" or "आवाज़ बढ़ाओ" are done at once, with the larger model.
- **"Pause the music"** pauses exactly what is playing, and tells you what it paused.

Tested with computer voices only, not with real people: of about 30 everyday commands with some room noise, two Indian voices got 27 of 31 and 24 of 30 right, and two American ones 59 of 61. The larger model understood all 16 Hindi recordings. Hiss, typing, coughs and claps were never taken for a command. Single words such as "mute" or "play" are missed most often; "play the music" works better.

### Hands-free: "Hey agentd"

Turn voice on, then tick **Listen for “Hey agentd”** in the same window or in the tray menu. Say it as "agent dee", on its own or with the command in the same breath.

- **It stops listening** after 30 seconds of quiet, or when you say "go to sleep". Say "stop" to end what it is doing.
- **The microphone stays on** while this is ticked, and the tray icon's label says so. A small model that comes with the app listens for the words on your computer; it uses about 7% of one processor core on a 2-core laptop, and hears nothing else.
- **The wake words are English.** What you say after them can be in the language you chose.
- **While the bar is open, anyone it hears can give it a command**, and so can a video. Keep the access level on "Ask before acting" when others are around. Payments always need a click, never a voice.

Measured with two computer voices, it heard 83 of 96 wake phrases, among them fast, slow, quiet and noisy ones; most it missed had a second voice almost as loud, or were said very fast. It did not wake once in 1.7 hours of recorded people reading aloud. Your voice, accent and room may do better or worse.

### Limits

agentd starts when you finish a sentence, not while you are still speaking, and it works from the window's controls and still pictures, not live video.

## Automations

Open **Automations** and choose a ready-made one, or say it in the chat: "every weekday at 7:30 tell me the weather in Darbhanga", "tell me when this mouse costs less than 600 rupees", "whenever a file lands in my Downloads, tell me what it is".

| When | |
| --- | --- |
| Once | At a date and time |
| Every day | At a time, on all or some weekdays |
| Every few minutes or hours | At most every 5 minutes, and only between certain hours if you like |
| A file arrives in a folder | Once the file is complete, so not in the middle of a download |
| You open an app | |
| agentd starts | |

- **It tells you** every time, only when there is something new, or only when it happens and then stops. The last two are for watching prices, results and news.
- **Ready to use**: remind me, morning briefing, price watch, tell me when it happens, follow a topic, new downloads, bills into an Excel sheet, start of the day, weekly PC check-up, drink water.
- **On your phone too**: tick **Also send it to my phone** after [linking a bot](#telegram-discord-and-slack).
- **If one fails**, a once or daily one that only reads is tried again twice, and then you are told. What may change things is never repeated by itself. **Earlier runs** shows the last 20.
- **Costs stay in hand.** Automations stop for the day at 2 million tokens; change this under **What it costs**. Reminders use no AI and always come.

Automations run only while agentd is running; it may be closed to the tray. A reminder that was due while the computer was off comes when agentd starts again. Watching works by looking every few hours or minutes: agentd does not yet react to a new email or calendar entry.

**Reminders and timers** in plain words need no AI: "remind me in 20 minutes to drink water", "remind me at 5:30 pm that the train goes", "10 minute baad yaad dilana dawai leni hai". Repeating ones, and longer sentences, are set up by the AI.

## Documents

Ask in plain words: "summarise this PDF", "make an Excel file of my expenses with a total", "write a leave application as a Word file", "change the food cost in budget.xlsx to 7000".

| | Read | Make | Edit |
| --- | --- | --- | --- |
| PDF | Yes, also scans | Yes; also join files and take pages out | No |
| Word (`.docx`) | Yes | Yes | Yes |
| Excel (`.xlsx`) | Yes | Yes, with formulas | Yes |
| PowerPoint (`.pptx`) | Yes | No | No |

- Making or editing a file asks you first, and shows what will be written.
- Photos, screenshots and scanned pages are read by looking at them, for which the AI you chose must read images.
- Making a PDF needs Edge, Chrome or Playwright's browser.
- If no app on your computer opens a file, agentd says so and offers something else, such as a PDF.
- Files with a password, and the old `.doc`, `.xls` and `.ppt` types, cannot be read.
- An Excel file with charts or pictures is not edited directly, because they would be lost.

## Connecting apps

Open **Tools**, click **Add an app** and choose one. Your browser opens the app's own sign-in page; agentd never sees your password. If a task needs an app you have not connected, the agent offers to connect it.

- **It stays connected.** The sign-in is kept in your system keychain and renewed by itself, also after a restart. **Remove** on the Tools page deletes it from your computer; to end the access itself, remove agentd in that app's own settings too.
- **Looking things up runs on its own; changing something asks you first.** Under **What it can do** you can set each action to **On its own**, **Asks first** or **Off**. Actions that look like spending money always ask.
- **Gmail and Google Calendar** go through [Zapier](https://zapier.com), because Google does not let a program register itself. You need a Zapier account, and what you use there passes through Zapier.
- **Any other MCP server**: under **Another app (advanced)**, enter its web address or the command that starts it. Its secrets are kept in agentd's `data/` folder.

The sign-in was tested with an app of our own that uses the same standard, not yet with a real account at each app listed here. If one does not connect, please [open an issue](https://github.com/Adityakk9031/agentd-desktop/issues).

## Models

Pick a provider in the chat box, paste your API key, and choose from that provider's current models. The key is checked with the provider, then stored in your system's keychain (Windows Credential Manager or macOS Keychain), not in a text file. Each run can use an **effort** level (low, medium, high) to trade speed and cost against quality.

| Provider | Key |
| --- | --- |
| OpenAI | `OPENAI_API_KEY` |
| Google (Gemini) | `GOOGLE_API_KEY` or `GEMINI_API_KEY` |
| Anthropic (Claude) | `ANTHROPIC_API_KEY` |
| xAI (Grok) | `XAI_API_KEY` |
| Also supported | OpenRouter, Groq, DeepSeek, Mistral, Ollama (local, free) |

If a model fails (out of credit, bad key, provider down), the next one in your list takes over. Desktop-app screenshots need a model that reads images; the big four all do.

## Install

### Windows app (no Python needed)

No release is published yet, so for now build the installer yourself (below). Once there is one, download `agentd Setup 1.0.0.exe` from [Releases](https://github.com/Adityakk9031/agentd-desktop/releases) and run it. The app is not code-signed yet, so Windows SmartScreen warns the first time: choose **More info**, then **Run anyway**. By default it installs for your user only, without administrator rights.

To build the installer (Python 3.11+ and Node.js 20+):

```bash
python desktop/build_runtime.py
```

```bash
cd desktop && npm install && npx electron-builder --win nsis
```

The installer appears in `desktop/dist/`.

### From source (Windows, macOS, Linux)

You need **Python 3.11+**. For the desktop app you also need **Node.js 20+**.

```bash
git clone https://github.com/Adityakk9031/agentd-desktop
```

```bash
cd agentd-desktop
```

```bash
pip install -e ".[models,browser,desktop,channels,voice]"
```

The browser features use Playwright. If you have Edge or Chrome installed, agentd uses it. Otherwise install Playwright's own browser:

```bash
playwright install chromium
```

Desktop app:

```bash
cd desktop
```

```bash
npm install
```

```bash
npm start
```

The app starts the agent in the background on your computer, on a random local port with a random access token. Closing the window keeps agentd in the system tray, so the shortcut and your automations go on working. To stop it, choose **Quit agentd** in the tray menu; the installed app can also **Start when I sign in** from there.

### Command line

```bash
python -m agentd doctor --ping
```

```bash
python -m agentd chat "Make a notes.txt on my Desktop with today's date"
```

```bash
python -m agentd chat --team "Compare the top 3 Python web frameworks on GitHub"
```

Add `--yes` to let it act without asking. Paying and handing steps to you still always need a person.

Other commands: `init` (write a starter `agentd.yaml`), `serve` (run the local API and the screens at `http://127.0.0.1:8000/app/`), `version`.

## Telegram, Discord and Slack

1. Make a bot: in Telegram, send `/newbot` to @BotFather; for Discord, make an application on [discord.com/developers](https://discord.com/developers/applications) and turn on its **Message Content Intent**. You get a token.
2. In agentd, open **Tools** and, under **Use it from your phone**, paste the token and click **Connect**. It is checked with the service and kept in your system keychain. No restart is needed.
3. Send the code agentd shows to your bot (invite a Discord bot to a server of yours first). The bot answers "Linked".

**Disconnect** stops the bot and forgets its token and the linked accounts. Slack needs two tokens, which go into `.env` (see [`.env.example`](.env.example)); restart agentd, then link your account the same way.

A code works once and for 10 minutes. Until an account is linked the bot obeys nobody, and it never obeys anyone else: strangers cannot give it tasks or press Approve. **Unlink** also stops what that account started. In a group, everyone can read the answers.

## Settings

Enter keys in the app, or put them in a `.env` file in the folder you run agentd from (see [`.env.example`](.env.example)); a key in `.env` wins over the keychain. The installed app keeps its files in `%APPDATA%\agentd`. Useful settings:

| Setting | What it does |
| --- | --- |
| `AGENTD_MODEL_DEFAULT` | Default model, for example `xai:grok-4.6` or `openai:gpt-5.4` |
| `AGENTD_MODEL_DEFAULT_FALLBACKS` | Models to try next, comma-separated |
| `AGENTD_EFFORT` | Default effort: `low`, `medium` or `high` |
| `AGENTD_WORKSPACE` | Where relative paths start (default: your home folder) |
| `PERMISSION_ALLOW` / `PERMISSION_ASK` / `PERMISSION_DENY` | Tool rules, as name patterns like `notion_*` |
| `TELEGRAM_BOT_TOKEN`, `DISCORD_BOT_TOKEN`, `SLACK_APP_TOKEN` with `SLACK_BOT_TOKEN` | Turn on the chat bots without the app. Telegram and Discord can also be connected under **Tools**. An empty value keeps a saved bot off |
| `AGENTD_KEYCHAIN=0` | Keep API keys in `.env`, and app sign-ins in a file in `data/`, instead of the keychain |
| `AGENTD_AUTO_RECALL=0` | Do not look up notes and past conversations before each task |
| `AGENTD_DESKTOP_SCREENSHOTS=0` | No screenshots of desktop apps (for models that cannot read images) |
| `AGENTD_OWN_BROWSER=0` | Use a separate browser window that is signed in nowhere, instead of your own Edge or Chrome |
| `AGENTD_DAILY_LIMIT` | Tokens a day at which automations stop, for example `500000`; `0` for no limit |
| `AGENTD_CONTROL_FRAME=0` | No orange frame around the window the agent uses |
| `AGENTD_TAKEOVER=0` | Do not wait when you use the mouse or keyboard, and no Esc-twice stop |
| `AGENTD_INSTANT=0` | Send even "open Notepad" to the AI |
| `ALLOWED_ORIGINS` | Web pages of your own that may use agentd, comma-separated (default: none) |

For per-role models (planner, worker, verifier) use `agentd.yaml`; run `python -m agentd init` for a commented example.

## Safety

The rules below are enforced in code, outside the model, so the AI cannot forget or talk its way past them.

- **Local only.** The server listens on `127.0.0.1`. The desktop app adds a random token so other programs on your computer cannot drive it. `agentd serve` has no token unless you set `AGENTD_API_TOKEN`, so programs on your computer can call it.
- **No other websites.** Requests from other web pages open in your browser are refused, including pages that pretend to be on your computer.
- **Only linked people** can use the Telegram, Discord and Slack bots.
- **Ask before changing anything** (unless you choose Full access): files, commands, opening things, desktop clicks and typing, signing in, and connected apps' actions that change something, except those you set to run on their own.
- **Approve routine actions** only lets the second AI check approve actions that stay on your computer (files, commands, opening things, desktop apps), and only when it clearly says yes. Anything else, or any error, still asks you. Sign-ins, connected apps, payments and hand-overs are never left to it.
- **Always ask** for anything that pays, orders or subscribes, for that one click only, and before connecting an app or setting up an automation from the chat (a plain reminder needs no question). A spoken yes is not enough for paying.
- **Closing is never forced.** Windows are closed as their X button does, so an app can still ask about unsaved work.
- **You see what Windows asks.** When a program asks something like "milk.txt already exists. Do you want to replace it?", the approval card shows that question, not only "Click Yes".
- **Off limits in every mode:**
  - files that hold keys and passwords (`.env`, `.ssh`, browser password stores)
  - system folders
  - destructive commands (formatting drives, deleting your home folder, changing user accounts or security settings)
  - pages on your computer or local network
  - agentd's own window, password managers and Windows security tools
  - typing into password boxes, in the browser or in desktop apps (they are also blacked out in the pictures the AI sees)
- **Nothing it reads can give it orders.** Web pages, files, messages and its own recalled notes are treated as information.
- **Unattended automations** may read and look things up. Anything that would change your computer is declined and reported, unless you let that automation make routine changes (checked by the second AI). Full access is never offered to an automation.
- **Audit log** of every approval and what it did, in `data/audit.db`.

These are guard rails, not a sandbox: a command you approve runs with your own rights.

## Your data

Everything stays in the `data/` folder where agentd runs (`%APPDATA%\agentd\data` for the installed app):
- automations, their last runs and results (SQLite)
- how many tokens the AI used per day (`usage.json`, only numbers)
- the audit log
- the agent's notes about you (`memory.md`) and past tasks (`conversations.jsonl`, secrets removed)
- your own skills
- saved website logins (encrypted; the key is in your system keychain)
- the browser profile
- the list of your connected apps, with your choices for them
- the chat accounts you linked
- the speech model, if you turned voice on

API keys, bot tokens and app sign-ins are in your system keychain. What you ask goes straight from your computer to the AI provider you chose. Web searches go to DuckDuckGo. Connected apps are contacted directly. The speech model is downloaded from Hugging Face.

## Updates

The app checks this repository's GitHub releases. When a newer version is out, it shows the release notes with **Update now**, installs it and restarts. Nothing is downloaded until you press the button. Running from a clone? Update with `git pull`.

To publish a release: set the same version in `agentd/__init__.py` and `desktop/package.json`, then push a matching tag (for example `v1.1.0`). The release workflow runs the tests, builds the package and the Windows installer, and creates the GitHub release.

## Development

```bash
pip install -e ".[dev,models,browser,desktop,channels,voice]"
```

```bash
python -m pytest
```

```bash
cd desktop && npm run e2e
```

`npm run e2e` drives the real app with your configured model: chat, an approval card, a change of mind, a follow-up, stopping a task, an agent team, recents, an automation, a reminder, the Tools page, the floating bar and the tray. Set `AGENTD_E2E_WAKE` to a WAV file that says “Hey agentd, open my downloads folder” to check the wake words too. `npm run smoke` checks the app starts and its screens work, without a model. [`docs/v1-test-checklist.md`](docs/v1-test-checklist.md) lists what to try by hand.

Layout:

```
agentd/
  runtime/    the agent loop, agent teams, skills, recall, task journal, corrections
  computer/   file, command, web, browser and desktop-app tools, documents, instant commands, hard safety rules
  safety/     approval gate and reviewer, permissions, keys, login vault, look-alike sites, audit log
  models/     model choice, providers, fallbacks, effort, token counts
  tools/      connected apps: which ones, signing in, and using their tools
  channels/   Telegram, Discord, Slack, setting up a bot, and who is linked to it
  services/   automations, what sets them off, reminders, task runner
  server/     local API and the app's screens (ui/)
  voice.py    speech to text on this computer; hearing.py tells it which words to expect
  skills/     bundled SKILL.md files
desktop/      Electron app and installer build
docs/         test checklist, and what people want from such an agent
tests/
```

See [`plan.md`](plan.md) for what is done and where the project is going, and [`docs/what-people-want.md`](docs/what-people-want.md) for why.

## Credits

The design borrows ideas from other open-source projects. The code is our own, except that the part that notices your mouse and keyboard follows Freefall's:

- [OpenClaw](https://github.com/openclaw/openclaw) (MIT): the browser snapshot view, skills, MCP connections, offering apps in the chat, the loop guard, and one-time and triggered automations.
- [Operator-Use](https://github.com/CursorTouch/Operator-Use) and [UFO](https://github.com/microsoft/UFO) (MIT): desktop windows as lists of controls.
- [UI-TARS](https://github.com/bytedance/UI-TARS-desktop) and [Agent-S](https://github.com/simular-ai/Agent-S) (Apache-2.0): acting on screenshot positions.
- [Windows-MCP](https://github.com/CursorTouch/Windows-MCP) (MIT): the control frame.
- [OpenMausBot](https://github.com/milind-soni/OpenMausBot) (Apache-2.0) and [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT): the reviewer approvals, recall and learned skills; from Hermes also ready-made automations that stay quiet when nothing is new.
- [Goose](https://github.com/aaif-goose/goose) (Apache-2.0) and [dusk bot](https://github.com/DuskBotAI/duskbot): finding apps a task needs, and automations made in the chat.
- [Freefall](https://github.com/walidboulanouar/freefall) and [Opensky](https://github.com/saadkamal/opensky) (MIT): taking the computer back, instant commands, the floating bar, and speech on your own computer that starts during your pause.
- [Jiwa](https://github.com/AryaBandhu/jiwa) (MIT): the wake words and closing tabs by voice.
- [AnyDive](https://github.com/jd-opensource/AnyDive), [localdive](https://github.com/EschatiaLabs/localdive) and [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) (Apache-2.0), and [Doppio](https://github.com/bigai-nlco/Doppio) (MIT): correcting a running task and talking over spoken answers.
- "Following the Agent" (Agentrail Research, 2026): the task journal and look-alike warnings.

Desktop control uses [uiautomation](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) (Apache-2.0). Documents use [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (Apache-2.0 or BSD-3-Clause), [pypdf](https://github.com/py-pdf/pypdf) (BSD-3-Clause), [openpyxl](https://foss.heptapod.net/openpyxl/openpyxl) and [python-docx](https://github.com/python-openxml/python-docx) (MIT). Speech uses OpenAI's Whisper (MIT) through [onnx-asr](https://github.com/istupakov/onnx-asr) (MIT). See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## License

[Apache License 2.0](LICENSE).
