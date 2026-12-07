# Index Prescript Device

A **User-Installable Discord App**: your own pocket Index terminal. Receive endless
procedural Prescripts as eerie cyan-on-black cards, fulfil or defy them, and climb the
Index Research Level hierarchy in any server, DM or group DM. No server admin rights and
**no privileged intents** (it never reads message content).

## Folder structure

```
index-prescript-device/
├── bot.py                # commands, persistent buttons, embeds
├── prescript_engine.py   # offline combinatorial Prescript generator (198 pool entries)
├── image_generator.py    # Pillow card renderer (800x1000)
├── database.py           # SQLite persistence + tiered XP progression
├── font.ttf              # bundled DejaVu Sans Mono (see FONT-LICENSE.txt)
├── Dockerfile            # for cloud hosts
├── requirements.txt
├── .env.example
└── emblem.png            # optional: your own emblem (or put it in assets/)
```

The layout is flat on purpose, so you can upload it from a phone without folders.

## Setup

### 1. Create the application

1. Open <https://discord.com/developers/applications> and click **New Application**.
2. **Bot** tab: click **Reset Token**, copy it. Leave all three **Privileged Gateway Intents OFF**.
   Keep **Public Bot** ON if other people should be able to install it.

### 2. Enable User Install

1. Open the **Installation** tab.
2. Under **Installation Contexts**, tick **User Install** (also tick **Guild Install** if you
   want to be able to add it to servers too).
3. Under **Default Install Settings**:
   - **User Install** → Scopes: `applications.commands`
   - **Guild Install** (if enabled) → Scopes: `applications.commands` and `bot`,
     permissions: *Send Messages*, *Embed Links*, *Attach Files*
4. Under **Install Link**, choose **Discord Provided Link** and copy it.

### 3. Run the bot

```bash
cd index-prescript-device
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then paste DISCORD_TOKEN into .env
python bot.py
```

The first start registers the slash commands globally (look for `Synced 2 global command(s)`).
The process has to stay running for the app to respond, so host it somewhere always-on if
you want it available 24/7.

### 4. Install it to your account

Open the install link from step 2.4 and choose **Add to My Apps**. Then in *any* chat, DM or
server type `/prescript`. If the commands do not appear yet, restart Discord (Ctrl/Cmd+R).

> In servers where the app is not installed, public replies need the **Use External Apps**
> permission. Without it, Discord only allows private (ephemeral) responses there.

## Deploy from your phone (Railway)

A phone cannot keep a bot running, so host it in the cloud. Railway deploys from GitHub using
only a browser. Pricing changes, so check <https://railway.com/pricing>; expect roughly a few
dollars a month for a bot this small.

1. **Unzip** the download with your Files app (tap the zip).
2. **GitHub:** create a repository, then *Add file → Upload files* and select every file
   (including `font.ttf` and `Dockerfile`). Do **not** upload a `.env` file. If the upload
   button is missing, switch your browser to "Desktop site".
3. **Railway:** *New Project → Deploy from GitHub repo* and pick the repository. It builds the
   `Dockerfile` automatically.
4. **Variables** tab on the service, add:
   - `DISCORD_TOKEN` = your bot token
   - `DATABASE_PATH` = `/data/prescripts.db`
5. **Volume:** add a Volume to the service and mount it at `/data`. Skip this and every XP
   total is wiped each time the service redeploys.
6. Watch the deploy logs for `Index Prescript Device online`, then install the app with the
   link from the Developer Portal (see Setup above).

Render's free tier sleeps when idle (which disconnects a bot) and Fly.io needs a command line,
so Railway is the easiest phone route.

## Commands

| Command | What it does |
|---|---|
| `/prescript receive [mode] [ephemeral]` | New card. `mode`: IRL, Digital or Mixed. 15% chance of an **URGENT** Prescript (double base XP, 60 min timer). Buttons: **Complete Prescript** / **Defy Prescript** |
| `/prescript complete [note]` | Fulfil your active Prescript from anywhere (the card may have scrolled away) |
| `/prescript profile` | Research Level, Lore Rank, XP bar, completed, streak, active Prescript countdown |
| **Issue Prescript** (right-click a user → Apps) | Public card tailored to their display name. Pure flavor: no XP, no state changes |

## Progression

Level `L → L+1` costs the XP of the tier `L` is in. Standard Prescript = 25 XP, so the
"Prescripts to promote" column matches the cumulative totals from the design.

| Research Lv. | Rank | XP / level | Cumulative XP at promotion | Standard Prescripts |
|---|---|---|---|---|
| 1–4 | Unmarked Citizen | 50 | Lv. 5 = 200 | 8 |
| 5–14 | Proselyte | 100 | Lv. 15 = 1,200 | 48 |
| 15–29 | Messenger | 150 | Lv. 30 = 3,450 | 138 |
| 30–49 | Proxy | 250 | Lv. 50 = 8,450 | 338 |
| 50–74 | Weaver | 375 | Lv. 75 = 17,825 | 713 |
| 75+ | Oracle's Proxy | 500 | — | — |

**Rewards:** standard = 25 XP, urgent = 50 XP, plus a streak bonus of +5 XP per prior
consecutive completion (cap +25). **Defy** resets the streak to 0 and sets your standing to
*Marked by a Proxy* until your next completion. Cloak length is `25 + 3 × level` cm (max 300),
with a descriptor that changes by length. Nothing is issued below Lv. 5.

## Behavior worth knowing

- **Anti-spam:** completing within 5 seconds of receiving a Prescript is refused.
- **Timers:** 24 h (standard) / 60 min (urgent). A lapsed Prescript can no longer be completed
  and carries no penalty. Change the windows in `.env`.
- **One active Prescript per user.** Receiving a new one supersedes the old one (no penalty).
  Only **Defy** costs you your streak.
- **Only the owner can press the buttons.** Other people get a private "not issued to you".
- **Buttons are persistent** (`DynamicItem`, ID encoded in the `custom_id`), so they still work
  after the bot restarts.
- **Anti-repetition:** each user's last 30 phrase-component IDs are stored in SQLite and are
  rerolled away. Cryptographic RNG (`secrets.SystemRandom`) throughout.

## Customizing

- **Emblem:** drop your own `emblem.png` next to `bot.py` (or into `assets/`). It gets the same cyan glow. With no
  file, a geometric pointing-hand-and-flower is drawn in code.
- **Font:** `font.ttf` (DejaVu Sans Mono) is bundled. Replace it with any monospace font
  (JetBrains Mono, Fira Code, ...) or set `FONT_PATH`.
- **Phrases:** edit the `_TRIGGERS`, `_DIRECTIVES`, `_CONSTRAINTS`, `_CLOSERS` lists at the top
  of `prescript_engine.py`. Tags: `I` = IRL, `D` = Discord, `B` = both. Template variables:
  `{m} {n} {nth} {hours} {h2} {sec} {big} {color} {word} {object} {letter}`.
  Append new entries at the end of a list so existing anti-repetition IDs stay valid.

Smoke tests: `python prescript_engine.py` prints sample Prescripts, and
`python image_generator.py` writes `preview_normal.png` and `preview_urgent.png`.

## Troubleshooting

- **Commands missing:** make sure `SYNC_COMMANDS=true` for at least one start, then restart Discord.
- **"Application did not respond":** the bot is offline or crashed; check the console.
- **Boxes or wrong font on cards:** check that `font.ttf` was uploaded, or set `FONT_PATH`.
- **XP resets after a redeploy:** the volume is missing; see step 5 of the Railway section.
