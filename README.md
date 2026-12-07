# Group Finder Discord Bot

A Discord bot that lets members of a gaming community create and join activity groups through a single persistent **Group Finder board** in a dedicated channel.

---

## Features

| Feature | Detail |
|---|---|
| `/findgroup` | Create a group — category dropdown → 5-field modal |
| `/joingroup` | Browse and join open groups via dropdown |
| `/mygroups` | View, edit, and manage your groups |
| `/groupinfo` | Show full roster and details for a group by ID |
| Board buttons | Find Group · Join Group · My Groups · Refresh |
| Persistent board | Single message, edited on every change |
| Reminders | Private DM 15 min before event (configurable) |
| Auto-cancellation | Groups below minimum attendance are cancelled automatically |
| Status lifecycle | OPEN → READY → STARTED → COMPLETED (and CANCELLED/FULL/EXPIRED) |
| Railway-ready | Dockerfile, persistent volume, GitHub auto-deploy |

---

## Bot Commands

### `/findgroup`
Opens a category selector, then a creation form.

**Form fields:**
- Group Title
- Date & Time (UTC) — format `YYYY-MM-DD HH:MM`
- Min / Max Players — format `4` or `4/8`
- Description
- Location / Notes *(optional)*

The creator is automatically added to the group roster.

### `/joingroup`
Displays a dropdown of all open groups. Prevents duplicate sign-ups and joining full groups.

### `/mygroups`
Shows your active groups. Select a group to:
- **Leave Group** (all members)
- **Edit Group** *(creator / server owner only)*
- **Cancel Group** *(creator / server owner only — requires a reason)*

### `/groupinfo <id>`
Shows full details and roster for a specific group.

---

## Group Status Lifecycle

```
OPEN  ──► READY ──► (event time)
                        │
              ┌─────────┴─────────┐
        min met?               min met?
              │                   │
           STARTED            CANCELLED
              │
        (auto_complete_hours)
              │
          COMPLETED
```

| Status | Meaning |
|---|---|
| OPEN | Accepting members, below minimum |
| FULL | Maximum capacity reached |
| READY | Minimum attendance reached |
| STARTED | Event began (minimum was met at start time) |
| COMPLETED | Event finished (auto after `AUTO_COMPLETE_HOURS`) |
| CANCELLED | Cancelled by creator, server owner, or insufficient attendance |
| EXPIRED | *(reserved for edge cases)* |

---

## Permissions

- **Cancel/Edit a group:** creator of the group OR the Discord server owner.
- The server owner check uses the actual `guild.owner_id` from Discord's API — it cannot be bypassed.
- All interaction validation happens server-side; bot respects no client-side role names.

---

## Reminders

All registered members receive a private DM **15 minutes before** the event starts (configurable via `REMINDER_MINUTES`).  
Reminders are **not** sent if the group is cancelled before the event.  
Reminder state is stored in the database — pending reminders are recovered automatically on bot restart.

---

## Setup

### 1. Create a Discord Application

1. Go to [discord.com/developers/applications](https://discord.com/developers/applications) → **New Application**.
2. Navigate to **Bot** → enable:
   - **Server Members Intent** *(required for member lookup and DMs)*
   - **Message Content Intent** *(required for board management)*
3. Copy the **Token** — you will need it as `DISCORD_TOKEN`.
4. Navigate to **OAuth2 → URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Bot Permissions: `Send Messages`, `Embed Links`, `Read Message History`, `View Channels`
5. Use the generated URL to invite the bot to your server.

### 2. Get IDs

Right-click your server icon → **Copy Server ID** → `DISCORD_GUILD_ID`  
Right-click the Group Finder channel → **Copy Channel ID** → `GROUP_FINDER_CHANNEL_ID`

*(Developer Mode must be enabled: User Settings → Advanced → Developer Mode)*

### 3. Local development

```bash
# Clone and set up
git clone <your-repo-url>
cd <repo>

# Create venv and install deps
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Configure
cp .env.example .env
# Edit .env — set DISCORD_TOKEN, DISCORD_GUILD_ID, GROUP_FINDER_CHANNEL_ID
# Change DATABASE_PATH to ./data/bgw_groups.db for local dev

# Run
python -m bot.main
```

---

## Railway Deployment (with GitHub auto-deploy)

This is the recommended production setup. Any commit pushed to your GitHub repo will trigger an automatic Railway rebuild and redeploy.

### Step 1 — Push to GitHub

```bash
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPO.git
git push -u origin main
```

### Step 2 — Create a Railway project

1. Go to [railway.app](https://railway.app) → **New Project**.
2. Choose **Deploy from GitHub repo**.
3. Select your repository.
4. Railway will detect the `Dockerfile` automatically.

### Step 3 — Add a Persistent Volume

The SQLite database must survive deployments.

1. In your Railway service → **Volumes** tab → **Add Volume**.
2. Set the mount path to `/data`.
3. This volume persists across all future deploys and restarts.

### Step 4 — Set environment variables

In Railway → your service → **Variables** tab, add:

| Variable | Value |
|---|---|
| `DISCORD_TOKEN` | Your bot token |
| `DISCORD_GUILD_ID` | Your server's numeric ID |
| `GROUP_FINDER_CHANNEL_ID` | Your board channel's numeric ID |
| `DATABASE_PATH` | `/data/bgw_groups.db` *(default)* |
| `BOARD_DESIGN` | `modern` / `dark` / `colorful` |

### Step 5 — Deploy

Railway deploys automatically on the first push. After that, **every `git push` to your connected branch triggers a fresh deploy** — no manual steps required.

```
Edit code  →  git commit  →  git push  →  Railway rebuilds & restarts bot
```

### Step 6 — Verify

Check **Logs** in Railway — you should see:
```
Logged in as YourBot#1234 (ID: ...)
Synced N application command(s) to guild ...
```

---

## Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `DISCORD_TOKEN` | *(required)* | Bot token |
| `DISCORD_GUILD_ID` | *(required)* | Server ID |
| `GROUP_FINDER_CHANNEL_ID` | *(required)* | Board channel ID |
| `DATABASE_PATH` | `/data/bgw_groups.db` | SQLite file path |
| `BOARD_DESIGN` | `modern` | `modern` / `dark` / `colorful` |
| `REMINDER_MINUTES` | `15` | DM reminder lead time |
| `AUTO_COMPLETE_HOURS` | `4` | Hours after STARTED → COMPLETED |
| `RETENTION_DAYS` | `30` | Days before purging old records |

---

## Visual Designs

Three board designs are available via `BOARD_DESIGN`:

| Value | Style | Accent colour |
|---|---|---|
| `modern` | Clean, minimal, Discord-native feel | Blurple `#5865F2` |
| `dark` | Polished, professional, gold accents | Amber `#FFB703` |
| `colorful` | Vibrant, gaming-forward | Coral `#FF6B6B` |

Change `BOARD_DESIGN` in Railway Variables and redeploy to switch styles.

---

## Project Structure

```
├── bot/
│   ├── main.py              # Bot class + entry point
│   ├── config.py            # Environment variable loading
│   ├── database.py          # Async SQLite layer (all DB operations)
│   ├── models.py            # Group, GroupMember, GroupStatus data classes
│   ├── cogs/
│   │   ├── board_cog.py     # Persistent board management
│   │   ├── group_commands.py# /findgroup, /joingroup, /mygroups, /groupinfo
│   │   └── task_cog.py      # Reminders, lifecycle, purge background tasks
│   └── ui/
│       ├── embeds.py        # Embed builders (3 designs)
│       ├── modals.py        # Discord modals (create, edit, cancel)
│       └── views.py         # Discord views, buttons, selects
├── Dockerfile
├── requirements.txt
├── railway.toml
└── .env.example
```

---

## Database Schema

```sql
groups (
    id, creator_discord_id, title, category, description, location,
    event_datetime_utc, minimum_players, maximum_players,
    status, cancellation_reason, created_at, updated_at
)

group_members (
    id, group_id, discord_user_id,
    joined_at, attendance_confirmed, reminder_sent
)

bot_config (key, value)   -- stores board_message_id
```

All timestamps are stored in UTC ISO 8601 format.  
Cancelled and completed groups are retained for `RETENTION_DAYS` before automatic deletion.

---

## Testing Locally

```bash
# 1. Set up two terminal windows
#    Window 1: run the bot
python -m bot.main

# 2. In Discord:
#    - Run /findgroup in your server → fill in the form
#    - Run /joingroup → join from another account
#    - Run /mygroups → view and manage
#    - Wait for the board to refresh or click Refresh
#    - To test reminders: create a group 16+ minutes in the future,
#      wait and watch for the DM at the 15-minute mark
#    - To test auto-cancellation: create a group with min=5 and only 1 member,
#      set the event time just a few minutes in the future
```

---

## Future Extensions

The architecture is intentionally thin and DB-centric so a web API layer can be added without touching the bot:

- A FastAPI service reading the same SQLite file (or migrated to PostgreSQL) could serve a website.
- The `Database` class methods map 1:1 to REST endpoints.
- The status lifecycle and reminder logic is fully in the DB and task layers, not in Discord-specific code.
