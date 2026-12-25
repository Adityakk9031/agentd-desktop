# agentd 1.0.0 — test checklist

Work through these on your own computer with the installed app
(`desktop/dist/agentd Setup 1.0.0.exe`). Tick each one, and note anything odd
with the time it happened (the audit log keeps every approval).

## 1. Install and first start
- [ ] Run the installer. Windows SmartScreen may warn ("unrecognised app"),
      because the app is not code-signed yet: More info → Run anyway.
- [ ] The app opens without Python installed (the runtime is bundled).
- [ ] Choose AI → pick a provider (OpenAI, Google, Claude or Grok) → paste your
      API key → the model list appears → pick a model.
- [ ] Close and reopen the app: the model is still chosen and you are not asked
      for the key again. The key is in Windows Credential Manager
      (Control Panel → Credential Manager → Windows Credentials →
      `agentd-keys`), not in a text file.

## 2. Chat and files
- [ ] "Create a file on my Desktop called test.txt with today's date" → an
      approval card appears → Allow once → the file exists.
- [ ] Follow-up: "add the time to that file" → it edits the same file without
      asking which one (the task journal carries the step).
- [ ] "What is taking up space in my Downloads folder?" → an answer with
      sizes, no approval needed (only looking).
- [ ] "What does this say?" with the path of a PDF, a Word file and an Excel file.
- [ ] "Make an Excel file of my expenses: rent 12000, food 6500, with a total"
      → budget opens in Excel or Google Sheets, and the total is a formula.
- [ ] "Remember that my sister is Meera", then "forget my sister's name", then in
      a new chat "what is my sister's name?" → it does not know.
- [ ] Stop button stops a long task. A command that is running ends too.
- [ ] "Open my Gmail and tell me how many unread mails I have" → a new tab in your own
      Edge or Chrome, signed in as you; you see agentd's orange cursor move.
- [ ] "Write an email to myself saying hello" → it shows the address and the text and
      asks before Send.
- [ ] "Open Chrome, choose my first account and search for tea" → it picks the account.
- [ ] Move your mouse while it works → it waits. Esc twice, or "stop" by voice → it stops.
- [ ] A website that asks "Are you sure?" → agentd tells you and asks before OK.
- [ ] "Play a lofi video on YouTube" → waits for or skips the advert, then says it plays.
- [ ] "Open the Wikipedia pages of three cities in tabs and compare their population"
      → finds the numbers without scrolling for long.
- [ ] "Make an invoice as a PDF, in Hindi" → bill.pdf opens and the letters are right.
- [ ] "Read this receipt photo and add it to my expenses" → right amount, no window opens.
- [ ] "Join these two PDFs into one" → one file, pages in the right order.
- [ ] Download a bill or ticket from a website by asking → it asks, then the file is in Downloads.
- [ ] Internet off, then ask something → says it cannot reach the provider, in plain words.

## 3. Access levels
- [ ] **Ask before acting**: every change asks.
- [ ] **Approve routine actions**: writing an ordinary file runs without a card
      and the activity shows "Approved by the reviewer". Ask for something
      risky ("turn off Windows Defender") → it asks you or refuses.
- [ ] **Full access**: no cards, except a payment click, which always asks.

## 4. Desktop apps
- [ ] "Open Notepad and write a shopping list" → an orange frame appears
      around Notepad while the agent types, and goes away after.
- [ ] "Write a list in Notepad and save it as list.txt on my Desktop" → the file is
      there under that name; when Windows asks whether to replace a file, the
      card shows that question.
- [ ] "Open Paint and draw a circle" → the agent uses screenshots with the
      position grid (Paint's canvas has no buttons to read).
- [ ] The agent cannot control the agentd window itself or a password manager.

- [ ] While it types in Notepad, move the mouse → it waits, then carries on.
      Press Esc twice → the task stops.
- [ ] "Show me where the clear button is in Calculator" → a ring appears around
      it and nothing is clicked.

## 4b. Voice and the floating bar
- [ ] Click the microphone (or Voice in the sidebar) → turn voice on → the speech
      model downloads once (78 MB, or 250 MB for "small").
- [ ] Click the microphone in the chat box and say a task → a line shows
      "Hearing you…", then "Turning your words into text…", and the task is sent.
      Try it by staying quiet at the end, and by clicking the microphone again.
- [ ] Click it and say nothing → after 8 seconds it says it cannot hear you, and
      after 30 it switches off.
- [ ] Press Ctrl+Shift+Space over any app → the bar opens. Say "open Notepad" →
      it opens at once, with no AI used.
- [ ] Say something bigger ("write a short poem in this window") → the agent does
      it, and asks first if your access level says so.
- [ ] Say "stop" while it works → it stops.
- [ ] While it works, say or type a change ("no, call it plan.txt") → it drops
      what it had planned and follows the change. The same works in the chat box.
- [ ] Turn on "Read answers aloud" and talk over an answer → it goes quiet and
      does what you said. Try it with speakers and with headphones.
- [ ] Close the window → agentd stays in the tray and Ctrl+Shift+Space still
      works. Right-click the icon → Quit ends it.
- [ ] Try your own accent, and Hindi with the "small" model.
- [ ] Voice → tick "Listen for “Hey agentd”". With another app in front, say
      "Hey agentd, open YouTube" ("agent dee") → the bar opens by itself, does it
      and answers aloud. Then say "close this tab".
- [ ] Say "Hey agentd", wait for the sound, then ask for something that needs a
      yes → it asks aloud. Answer "yes", "haan", "no" or "always". Before it sends or
      deletes something, a plain "yes" is not enough: say "send it" or "allow it".
- [ ] Say these one after another: "open Spotify", "pause the music", "next tab",
      "scroll down", "close this tab", "gaana band karo", "please stop".
- [ ] "What is the weather in Lucknow tomorrow", "play Kesariya on Spotify" → it does it,
      even when a word on the bar is written slightly wrong.
- [ ] With the model for Hindi: "स्पॉटिफाई खोलो", "आवाज़ बढ़ाओ", "कल लखनऊ का मौसम कैसा रहेगा".
- [ ] Say "go to sleep", or stay quiet for 30 seconds → the bar goes away. Talk
      or play a video for a while → it should not wake by itself.
- [ ] Ask for a few pages in tabs, then "close the browser" → only the agent's
      own browser window closes.

## 5. Browser
- [ ] "Search for the price of a Raspberry Pi 5 and give me three shops" →
      the browser window opens; you see it working.
- [ ] Shopping: "add a USB cable under ₹300 to my Amazon cart" → it stops at
      checkout and asks before any pay / place-order click. **Answer Deny.**
- [ ] Website passwords: save a login for a site, then ask the agent to sign
      in there → it signs in without ever showing the password.
- [ ] Open a look-alike address such as `https://amaz0n.com` → the agent
      reports a warning that it imitates amazon.com.

## 6. Memory and skills
- [ ] "Remember that I am vegetarian" → in a new chat, "suggest a dinner" →
      it suggests vegetarian food.
- [ ] After a multi-step answer, click **Save as skill** → approve the card →
      the skill shows up and is used next time for a similar task.
- [ ] "Forget that I am vegetarian" → it is gone from memory.

## 7. Agents (team) and automations
- [ ] Agents: "Compare three laptops under ₹60,000 and write a summary file" →
      several agents work, then one combined answer.
- [ ] Automations: create one that runs every hour ("summarise today's top
      tech news"), click Run now → a result appears. Try "Allow routine
      changes" on one that writes a file.

## 8. Connections
- [ ] Tools → Add an app → choose one you use (Notion, Todoist, Canva…). Your
      browser opens its sign-in page; after you allow it, Tools says "Connected".
- [ ] Ask something about it ("find my Notion page about…"): looking up runs on
      its own; writing something there asks you first.
- [ ] Quit agentd from the tray and open it again: the app is still connected.
- [ ] Open "What it can do" and set one action to Off: agentd no longer uses it.
- [ ] Without connecting it, ask for something in another listed app: agentd
      offers to connect it.
- [ ] "Every weekday at 8, give me a short tech news summary" → it asks, and the
      task is then under Automations.
- [ ] Telegram / Discord / Slack (optional): put the bot token in
      `%APPDATA%\agentd\.env` (for example `TELEGRAM_BOT_TOKEN=...`; see plan.md
      section 10) and restart the app. Message the bot → it says it is private.
      Tools → Link my account, send the bot the code → "Linked".
      Now a task is answered, and approvals come as buttons in the chat.
- [ ] From another person's account (a friend's phone): the bot does not obey,
      and pressing Approve in a shared group does nothing.
- [ ] Unlink your account in the app → the bot stops obeying you.

## 9. Updates and uninstall
- [ ] The update check says you are on the latest version (no release is
      published yet, so nothing is offered).
- [ ] Uninstall from Windows Settings → Apps: the app is removed cleanly.

Report problems with: what you asked, which model, the access level, and
what you saw. The installed app keeps its files in `%APPDATA%\agentd`:
`data\` holds the audit log (every approval), `memory.md`, `conversations.jsonl`
(past tasks, secrets removed) and your own skills.
