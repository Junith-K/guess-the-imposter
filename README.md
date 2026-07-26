# Guess the Imposter Discord Bot

A Discord social-deduction game for three or more players. Most players receive the same question by DM, while one randomly selected imposter receives a similar question. Everyone answers publicly, discusses the responses, and votes for the imposter.

## Features

- Nine Discord slash commands
- 500 Full-Squad-style normal/imposter question pairs
- Configurable rounds and voting timers
- Optional untimed voting
- Persistent, independent 500-question rotation for each Discord server
- Automatic scoring and final leaderboard
- Player, host, DM-failure, and server-leave handling
- Independent games in multiple Discord servers

## Requirements

- Python 3.10 or newer recommended
- A Discord account with permission to add apps to the target server
- A Discord application and bot token
- Players who allow direct messages from server members

## Discord application setup

### 1. Open or create an application

1. Open the [Discord Developer Portal](https://discord.com/developers/applications).
2. Select the existing Guess the Imposter application. If one does not exist, select **New Application** and create it.
3. Open the application's **Bot** page. New Discord applications normally have a bot user already.
4. Under **Token**, copy the existing token if Discord makes it available. Otherwise, select **Reset Token** and securely save the new value.

Treat the bot token like a password. Never share it, paste it into Discord, or commit it to Git. Resetting the token invalidates the previous token, so every running deployment must then be updated.

### 2. Enable the required intent

On the **Bot** page, scroll to **Privileged Gateway Intents** and enable:

- **Server Members Intent**

The bot uses this intent to maintain the guild member cache and detect players leaving during a game. Message Content and Presence intents are not required.

### 3. Configure the installation link

On the application's **Installation** page:

1. Enable **Guild Install** as an installation context.
2. Select **Discord Provided Link** under Install Link.
3. Under the Guild Install defaults, add these scopes:
   - `bot`
   - `applications.commands`
4. Request these bot permissions:
   - **View Channels**
   - **Send Messages**
5. If games will be played inside threads, also request **Send Messages in Threads**.
6. Save the settings and copy the installation link.

Do not request Administrator. The bot does not need moderation, message-history, role-management, or channel-management permissions.

### 4. Invite or reinvite the bot

Open the installation link, choose **Add to server**, select the server, and authorize the app. The person authorizing it must have the server permission required by Discord to manage/install apps.

Kicking the bot only removes it from that server. It does not delete the Discord application or invalidate the bot token, so the same installation link can be used to add it again.

If needed, a manual server-install URL can be constructed by replacing `APPLICATION_ID` with the value from the application's **General Information** page:

```text
https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&permissions=3072&integration_type=0&scope=bot%20applications.commands
```

The Application ID is public and is used for the invite. It is different from the secret bot token. No server/guild ID is needed by this project.

## Local installation

### macOS and Linux

```bash
git clone https://github.com/Junith-K/guess-the-imposter.git
cd guess-the-imposter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

### Windows PowerShell

```powershell
git clone https://github.com/Junith-K/guess-the-imposter.git
cd guess-the-imposter
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and set the token:

```dotenv
DISCORD_TOKEN=your_bot_token_here
```

Do not add quotes, a `Bot ` prefix, an Application ID, or a server ID to this value.

Question rotation is stored automatically in `data/question_rotation.db` for
local use. For a hosted deployment, configure a durable PostgreSQL database so
the server-specific decks survive process replacement and redeployment:

```dotenv
QUESTION_DATABASE_URL=postgresql://user:password@host/database
```

The common `DATABASE_URL` variable is also recognized. If neither PostgreSQL
variable is present, `QUESTION_STATE_DB_PATH` can optionally change the local
SQLite location. A SQLite file only survives hosting redeployments when its
directory is on a durable volume.

## Running the bot

With the virtual environment activated, run:

```bash
python bot.py
```

A successful startup prints messages similar to:

```text
Synced 9 global commands
Logged in as Guess the Imposter (ID: ...)
```

The bot also starts a small health endpoint on port `8000`. Open `http://localhost:8000/` to check the process; it should return `Bot is running.`

In Discord, run `/ping`. The bot should respond with `Pong!`.

The slash commands are synced globally at startup. They are available in every server where the application is installed with the `applications.commands` scope. There is no development guild mode and no `DEV_GUILD_ID` configuration.

## Question research

The production bank contains 500 close adaptations of the channel's recurring
question formats and pairing mechanic. All pairs live in the single
`QUESTION_PAIRS` list in `questions_custom.py` and contain only `normal` and
`imposter` fields. The wording is not a bulk verbatim transcript copy.

A separate optional script can inspect question patterns from relevant Full
Squad uploads:

```bash
python -m pip install -r requirements-research.txt
python scripts/research_full_squad_questions.py \
  --max-videos 200 \
  --output research/full_squad_question_patterns.txt
```

The script searches the channel's Videos and Shorts tabs for imposter, liar,
and faking-game titles. It inspects English caption tracks in memory and keeps
at most one short, clean prompt candidate plus its timestamp, video title, and
source URL. It does not download or archive full transcripts. The resulting
text file is a research trail, not a question bank; production questions
should be newly written or substantially paraphrased.

To research another batch without repeating videos from an earlier report:

```bash
python scripts/research_full_squad_questions.py \
  --max-videos 300 \
  --exclude-report research/full_squad_question_patterns.txt \
  --output research/full_squad_question_patterns_300_more.txt
```

YouTube can occasionally reject or rate-limit individual caption requests.
Those videos are skipped, and the script continues until it has inspected the
requested number of available caption tracks or runs out of matching uploads.
Use `--workers 1` if YouTube starts returning repeated rate-limit errors.

## Keeping the bot online

The bot is online only while `python bot.py` is running and connected to Discord. Reinviting it does not start the Python process.

For continuous operation, run it on an always-on computer, virtual machine, container, or Python-capable hosting service. Configure the service with:

- Start command: `python bot.py`
- Secret environment variable: `DISCORD_TOKEN`
- Secret PostgreSQL URL: `QUESTION_DATABASE_URL` (recommended for durable question rotation)
- Working directory: the repository root
- Python dependencies: `requirements.txt`

The Flask endpoint is only a health/keep-alive endpoint. It does not host or restart the bot by itself. The current server listens on port `8000`; configure the hosting service accordingly.

## Commands

| Command | Parameters | Description |
| --- | --- | --- |
| `/ping` | None | Check whether the bot is responding |
| `/startgame` | `rounds`, `timer`, `no_vote_timer` | Create a lobby |
| `/join` | None | Join the active lobby |
| `/start` | None | Start the game; host only |
| `/answer` | `text` | Submit an answer, up to 500 characters |
| `/vote` | `user` | Vote for another participating player |
| `/scoreboard` | None | Show current scores |
| `/endgame` | None | End the game; host only while the host remains |
| `/endround` | Optional `user` | End voting and optionally remove a player |

`/startgame` options:

- `rounds`: 1–20; default `4`
- `timer`: 10–600 seconds; default `90`
- `no_vote_timer`: when `true`, wait until all remaining players vote

## Playing a game

1. The host runs `/startgame`.
2. At least three players run `/join`.
3. The host runs `/start`.
4. Each player receives a question by DM.
5. Players submit answers with `/answer` in the server channel.
6. Once every answer is submitted, the bot reveals the answers and the normal question.
7. Players discuss and use `/vote` during the voting period.
8. The bot reveals the imposter, awards points, and starts the next round.
9. After the final round, the bot displays the leaderboard and winner or winners.

Players must allow DMs from server members. The bot tests DM delivery when a player joins and removes players whose round question cannot be delivered.

## Scoring

- A non-imposter who correctly votes for the imposter earns 1 point.
- The imposter earns 2 points if another player receives the most votes.
- The imposter earns 2 points when voting ties or no votes are cast.
- If the imposter receives the unique highest vote count, the imposter is caught and receives no escape points.

## Project structure

```text
guess-the-imposter/
├── bot.py                 Discord client, commands, events, and health endpoint
├── game_manager.py        Lobby, rounds, voting, scoring, and cleanup
├── question_rotation.py   Persistent per-server shuffled question decks
├── questions_custom.py    All 500 normal/imposter question pairs
├── requirements.txt       Python dependencies
├── requirements-research.txt
│                            Optional caption-research dependency
├── research/              Source-linked question-pattern research notes
├── scripts/               Optional research and maintenance scripts
├── .env.example           Safe environment-variable template
└── README.md              Setup and usage documentation
```

Active games and scores are stored in memory, so restarting the process ends
current games. Question-deck progress is stored separately and survives
restarts. On hosted deployments, use PostgreSQL or a durable volume if the deck
must also survive service replacement and redeployment.

## Troubleshooting

### The bot appears offline

1. Confirm `python bot.py` or the hosting service is still running.
2. Check the logs for `Logged in as ...`.
3. Confirm `.env` exists and contains a current `DISCORD_TOKEN`.
4. If the token was reset in the Developer Portal, update `.env` or the hosting secret and restart the service.
5. Confirm **Server Members Intent** is enabled on the application's Bot page.

### The bot is online but slash commands are missing

1. Reinstall the app using an installation link containing `bot` and `applications.commands`.
2. Restart the bot and check for `Synced 9 global commands`.
3. Check **Server Settings → Integrations** for command restrictions.
4. Confirm the bot can view the channel where commands are being used.

### Commands respond with a permissions error

Ensure the bot role and the specific channel allow **View Channel** and **Send Messages**. Channel overrides can deny permissions even when the server-level role allows them.

### Players cannot join

Players must enable direct messages from server members. At least three successfully joined players are required to begin or continue a game.

## Security notes

- `.env` is ignored by Git and must remain uncommitted.
- Commit `.env.example`, but never put a real token in it.
- Reset the token immediately if it appears in source code, logs, screenshots, or chat messages.
- Request only the Discord intents and bot permissions documented above.
