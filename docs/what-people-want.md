# What people want from a personal agent

Read on 25 December 2026, to decide what agentd does next. Counts are comments that mention a
subject, found by keywords: a guide to what matters, not a survey.

**Where from**

- Hacker News, five whole threads, about 2,070 comments: [Who is using OpenClaw?](https://news.ycombinator.com/item?id=47783940) (382),
  [Muse, Meta's personal agent](https://news.ycombinator.com/item?id=49615537) (741), [OpenClaw is changing my life](https://news.ycombinator.com/item?id=46931805) (509),
  [What Apple intelligence should have been](https://news.ycombinator.com/item?id=46893970) (400), [I don't want AI agents controlling my laptop](https://news.ycombinator.com/item?id=45188982) (40).
- GitHub: the most upvoted issues of OpenClaw (397k stars, MIT), Hermes Agent (276k, MIT) and goose (58k, Apache-2.0), and how
  OpenClaw and Hermes do automations.
- Not read: Reddit and X. They refuse automated reading. A Lobsters search gave nothing usable.

**What people use such an agent for** ("Who is using OpenClaw?", 382 comments; servers and coding, 86, left out)

| Wish | Comments | agentd |
| --- | --- | --- |
| Use it from the phone | 44 | Telegram, Discord, Slack. **New:** the bot is set up in the app by pasting its token |
| Email | 39 | In your own browser, asking before anything is sent |
| Notes, to-dos, memory | 34 | Files, memory, and apps such as Notion and Todoist |
| Daily briefing, news digest | 33 | **New:** ready-made, and it comes to you as a notification or on the phone |
| Reminders, calendar | 27 | **New:** "remind me at 6 to…", in English and Hinglish, without the AI and free |
| "Watch this and tell me" | 15 | **New:** quiet until it happens, then tells you and stops |
| Research | 15 | Web search with sources |
| Shopping, bookings | 13 | Finds and compares; you make the payment |
| Voice | 11 (49 in the Apple thread) | On this computer, English and Hindi |

**What annoys them** (the same thread)

| Problem | Comments | agentd |
| --- | --- | --- |
| Set-up and tinkering | 45 | An installer, and keys and bots entered in the app |
| "What would I use it for?" | 38 | **New:** ten ready-made automations |
| Cost, surprise bills | 36 | **New:** tokens under every answer, and a daily limit for automations |
| Security, trust | 36 | Asks before it sends, pays or deletes; a bot obeys only linked accounts |
| Breaks, unreliable | 35 | **New:** a failed check is tried again twice, and you hear of it if it still fails. A history of runs |

In the upvoted issues people ask most for a Windows app, more models and search services, spoken
conversation, and separate rights for each user. OpenClaw's own guide starts with "remind me in
20 minutes"; Hermes comes with ready-made automations and stays silent when nothing is new. Both
ideas are now in agentd, with our own code.

**Still open**

- Starting on a new email or a calendar entry, instead of looking every few hours.
- A quick conversation while a long task runs beside it, as people praise in Grok Bot.
- A backup of agentd's own data (29 votes at Hermes).
- Phones: agentd must be running on the computer; there is no app of its own.
