# Mini App feature inventory and command parity

The Telegram Mini App is the owner-only control center for Matrix. Every
command in `COMMAND_CATALOG` stays available in chat; the visible Telegram
menu is intentionally short (`/start`, `/help`, `/new`, `/cancel`), and the
Mini App covers the daily work, agent, system and settings controls. This
inventory maps each chat command to its Mini App equivalent before and after
that menu reduction.

Legend for parity:

- **Full** — the command's user-facing capability is available in the Mini App.
- **Partial** — the main use is in the Mini App, while some specialized flags
  or diagnostics remain chat-only.
- **Chat only** — deliberately kept as a chat command (diagnostics, exports,
  session surgery); it is not removed and still works with `/command`.

## Command parity matrix

| Command | Category | Mini App screen and control | Parity | Chat fallback |
| --- | --- | --- | --- | --- |
| `/start` | basic | Today (landing screen); Settings → Profile link | Partial | Greeting and `/start link_<code>` stay in chat; menu button |
| `/menu` | basic | Top tabs: Today, Work, Agents, System, Settings | Full | Legacy keyboard menu still works |
| `/music` | basic | System → Speaker status/open; Speaker legacy screen keys and phrase | Full | `/music <phrase>` still sends to the speaker |
| `/weather` | basic | Today weather hero; Weather legacy screen; Settings → city | Full | `/weather [city]` still works |
| `/watch` | basic | System → Watch pause/resume and "Check now" | Full | `/watch on, off, now` still works |
| `/goals` | work | Work → Goals: approvals, questions, add/edit/pause/resume/done/drop | Full | `/goals ...` still works |
| `/models` | work | Agents → Model roles, Providers toggle/billing, Paid fallback | Full | `/models ...` still works |
| `/autonomy` | work | Agents → Autonomy level, limits, executor | Full | `/autonomy ...` still works |
| `/nodes` | server | System → Devices: pair, approve, allow/deny, remove, cancel job | Full | `/nodes ...` still works |
| `/ext` | server | System → Extensions: permissions consent enable, disable, check | Full | `/ext ...` still works |
| `/matrix` | server | System → Health, events, usage, audit, server details; Settings → Memory | Partial | `/matrix status, memory, events, usage, limits, history, help` still works |
| `/help` | basic | — (chat help stays the command reference) | Chat only | `/help` / `/help all`; menu button |
| `/ping` | basic | — (System health shows service health, not latency) | Chat only | `/ping` |
| `/version` | basic | System → server details shows uptime; build version stays in chat | Partial | `/version` |
| `/status` | work | System → Health, usage, watch; Work → Work tab; Today alerts | Partial | `/status [full, server, work, jobs]` still works |
| `/sessions` | work | Work → Work tab sessions and "Stop all" | Partial | `/sessions [refresh, id, save, load]` still works |
| `/agent` | work | Agents → OpenCode catalog; effective setting `agent` edit/reset | Full | `/agent [list, set, reset]` still works |
| `/model` | work | Agents → OpenCode models; `agent_model` / `direct_model` settings; roles | Partial | `/model list, set, direct set, reset, voice set, text set` still works |
| `/context` | work | — (diagnostic) | Chat only | `/context [session_id]` |
| `/compact` | work | — (session maintenance) | Chat only | `/compact [status, now]` |
| `/reset` | work | Settings → New chat only resets dialogue; session reset stays in chat | Partial | `/reset [confirm]` |
| `/new` | work | Today quick action "New chat"; Settings → New chat | Full | `/new`; menu button |
| `/session` | work | — (named sessions stay in chat) | Chat only | `/session <name or id>` |
| `/jobs` | work | Work → Work tab: running, unresolved, failed, finished jobs | Full | `/jobs [active, recent]` still works |
| `/result` | work | Work → run panel result; legacy result button; System events/audit | Full | `/result <id>` still works |
| `/cancel` | work | Work → run panel "Request cancellation"; sessions "Stop all" | Partial | `/cancel`; menu button |
| `/ask` | work | — (plain chat text reaches the assistant) | Chat only | `/ask <text>` |
| `/memory` | memory | Settings → Memory screen (list/add/delete facts) | Partial | `/memory list, search, add, forget, clear` still works |
| `/search` | memory | — (transcript/history search stays in chat) | Chat only | `/search <query>` |
| `/notes` | memory | Today → Notes add/edit/delete | Full | `/notes ...` still works |
| `/export` | memory | — (file export stays in chat) | Chat only | `/export [dialogue, notes, all] ...` |
| `/templates` | memory | — (task templates stay in chat) | Chat only | `/templates [list, run, add, del]` |
| `/remind` | personal | Work → Reminders add/snooze/delete | Full | `/remind ...` still works |
| `/tasks` | personal | Work → Tasks add/done/reopen/delete | Full | `/tasks ...` still works |
| `/calendar` | personal | Today → Calendar add/delete and next-week list | Full | `/calendar [today, tomorrow, week, add]` still works |
| `/today` | personal | Today page: weather, timeline, calendar, tasks, notes | Full | `/today` still works |
| `/digest` | personal | Settings → Notifications toggle/quiet hours controls delivery | Partial | `/digest [morning, evening, preview]` still works |
| `/servers` | server | System → Health gauges, watch; Server legacy screen details | Full | `/servers [main, second]` still works |
| `/logs` | server | — (owner-only log tail stays in chat) | Chat only | `/logs [service] [lines]` |
| `/disk` | server | System → Health disk gauge | Full | `/disk [data]` still works |
| `/uptime` | server | System → Health uptime; Server legacy screen | Full | `/uptime` still works |
| `/alerts` | server | System → Watch problems; Today server alerts | Partial | `/alerts [status, mute, test]` still works |
| `/settings` | settings | Settings → effective settings, voice, style, notifications, preferences | Full | `/settings` still works |
| `/profile` | settings | Settings → Profile: identity, channels, link/unlink | Full | `/profile` still works |
| `/style` | settings | Settings → Style segmented control; Preferences response style | Full | `/style short, normal, detailed` still works |
| `/voice` | settings | Settings → Voice segmented control | Full | `/voice on, off, auto` still works |
| `/notify` | settings | Settings → Notifications toggle and quiet hours | Full | `/notify on, off, status, quiet` still works |
| `/link` | settings | Settings → Profile link sheet | Full | `/link [code]` still works |
| `/unlink` | settings | Settings → Profile unlink (confirmed) | Full | `/unlink` still works |
| `/whoami` | settings | Settings → Profile identity line (user, canonical, chat, role, surface, timezone) | Full | `/whoami` still works |
| `/audit` | security | System → Audit list | Full | `/audit [limit]` still works |

## Mini App screens and legacy routes

Five top-level tabs replace the old menu grid while every legacy screen remains
addressable:

| Tab (`?s=`) | Child / legacy screens | Purpose |
| --- | --- | --- |
| Today (`today`) | Weather (`weather`) | Greeting, weather, calendar timeline, tasks summary, notes, attention alerts, quick actions |
| Work (`work`) | Plan (`plan`) | Shared tabs: Work (agent launcher with tappable target/agent/model pickers, searchable model list, outdated node-agent warning, working directory preview, real model effort variants, running/failed/finished jobs, sessions), Tasks, Reminders, Goals |
| Agents (`agents`) | — | Segmented Models / Providers / Automation: scoped agent/config pickers, role rules with model/effort/fallback/token pickers, OpenCode catalog, providers and paid fallback, autonomy level/limits/executor |
| System (`system`) | Speaker (`speaker`), Server (`server`) | Segmented Overview (health/watch/speaker), Usage, Journal (events/audit), Devices (nodes/extensions) |
| Settings (`settings`) | More (`more`), Memory (`memory`) | Segmented General (voice/style/city/keyboard/new chat/effective settings), Behavior (notifications/preferences), Profile (identity/integrations/memory) |

Segment memory keeps the last Work/Plan segment per screen; legacy links and
bookmarks keep working through the tab bar and back buttons.

## Safety and parity checks

- Confirmation stays server-side (`run.prepare` → read-only preview →
  `run.confirm` with the preview token; `run.retry` prepares a fresh preview
  and requires a fresh confirmation).
- Extension enabling requires the manifest fingerprint shown in the consent
  sheet; a stale fingerprint is refused with `ext_changed`.
- Destructive management actions (role/provider resets and toggles, autonomy
  and executor changes, device removal/denial/cancellation, extension disable,
  profile unlink, note/event/goal deletion) ask for explicit confirmation in
  the UI.
- The visible chat menu is exactly `/start`, `/help`, `/new`, `/cancel`
  (`core/telegram/commands.py`); all 51 catalog commands remain callable and
  are covered by `tests/services/miniapp/test_inventory.py`.
