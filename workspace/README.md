# Vesper workspace

Vesper brings Company Brain records, saved conversations and assistant replies into one room. It runs on a single host. Open the same host from each authorized device to see the same saved rooms.

![The account-free Vesper demo with two sample Telegram topics](../docs/workspace.png)

## Start with the demo

Use Python 3.10 or newer and Node 18 or newer. Run these commands from the repository root.

**Windows PowerShell**

```powershell
python -m venv workspace/.venv
workspace/.venv/Scripts/python.exe -m pip install -r workspace/requirements.txt
npm run workspace -- --demo
```

**macOS or Linux**

```sh
python3 -m venv workspace/.venv
workspace/.venv/bin/python -m pip install -r workspace/requirements.txt
npm run workspace -- --demo
```

Open [the demo](http://127.0.0.1:48763). The demo uses synthetic data, has its own database and disables assistant and device discovery. Pick **Telegram**, open **Main**, choose **Continue in a room** and save a note. Click the source under the message to see the original snapshot. Open **Skills & apps** to inspect the sample queue. Try the picture button to switch artwork.

## Connect your brain

Stop the demo with Ctrl+C. Run `npm run workspace` and visit [the local app](http://127.0.0.1:48760). The launcher looks for the project virtual environment first. Set `VESPER_PYTHON` to choose an interpreter, `VESPER_PORT` to change the normal port and `VESPER_DISPLAY_NAME` to customize the greeting.

The default catalog reads the following files when present.

| Source | What appears |
| --- | --- |
| `NOW.md`, `decisions.md`, `handoff/*.md` | Current priorities, decisions and session summaries |
| `departments/*.md`, `state/*.md`, `state/archive/*.md` | Briefs and active and archived ledgers |
| `.claude/skills/*/SKILL.md` | Skill instructions you can preview and attach |
| `workspace/data/context/` | NOW.md, today.md, README.md and Markdown files directly under notes and ledgers |
| `workspace/data/lanes/*.md` | Saved Telegram feeds |
| `workspace/data/projects/<project>/*.md` and `*.txt` | Project files, grouped by folder |
| `workspace/data/skills/*/SKILL.md` | Extra skills and Markdown in each skill's references folder |
| `workspace/data/apps/` | Read-only Markdown and JSON snapshots with simple filenames like release-queue.json |
| `workspace/data/radar/reports/*.md`, `workspace/data/shared-memory/memories.jsonl` | Reports and saved text memories |

Set `VESPER_WORK_ROOT` to use an export directory alone. This replaces the default catalog, including repository records. The catalog limits ordinary sources to 500 files and skips files over 512,000 bytes. Vesper does not crawl linked vaults or access the optional Postgres index. Use the [indexer](../README.md#retrieval-the-optional-second-stage) for the wider vault search.

## Find the files you use

![Library in the sample workspace](../docs/library.png)

Open **Library** on the home screen or sidebar. Choose a project to narrow the counters and file list. Open a file to see its contents and activity, change its project or attach it to the current room. Use the star to pin it. Filing and pinning leave the original file in place.

- **Today** and **7 days** use the current device’s local calendar. Opens, attachments and retrieved passages count as uses. A file counts once in each summary even when you use it several times. **Most used** sorts by frequency.
- **Modified** switches the period filter to file changes or the import date. Sync and checkout can change timestamps. The counters always reflect use in Vesper.
- **Skills** collects skills and references. Search matches the title, file name, kind and project. Use workspace search for full text.

Vesper sees files in the catalog and the imports you choose. It cannot see unrelated desktop activity. The activity log starts with this version. Existing attachments also count.

## Import mail and files

In **Imports**, select UTF-8 EML, CSV, Markdown, JSON or text files and choose **Preview files**. Expand items, check the ones you need, pick a project and choose **Import selected**. Outlook CSV exports with `Subject` and `Body` columns produce one item per message. Other CSV files become a single text record. EML imports extract readable text and skip attachments. Export individual messages before importing a PST or MSG archive.

Each batch can contain up to 100 items and 160 KB of input. A document has a 60,000 character limit and an API request has a 256,000 byte limit including JSON encoding. Split large batches. Vesper stores up to 500 imported documents separately from ordinary files. Repeating an import with identical project, title and content skips that copy.

Review sensitive material before saving. Imported text joins private search, room attachments and retrieval. A memory lookup may send excerpts to your selected provider. **Remove import** removes the searchable copy. Existing room snapshots and published excerpts persist independently.

### Connect Composio and inspect MCP servers

1. On a trusted host, sign into Codex CLI and configure your MCP servers. If needed, register Composio with `codex mcp add composio --url https://connect.composio.dev/mcp` and authenticate with `codex mcp login composio`. Use the account that owns your connections.
2. Set `VESPER_CODEX_MCP=1` for the workspace process and restart it. In PowerShell use `$env:VESPER_CODEX_MCP = '1'` before `npm run workspace`. In a POSIX shell use `VESPER_CODEX_MCP=1 npm run workspace`.
3. Open **Connections → Check connections**. This starts the host’s configured Codex MCP servers. Review what they run before enabling discovery. Expand a server to inspect its reported tools and authentication state. A server name in the repository’s `.mcp.json` only indicates configuration. Tool discovery cannot establish quota or billing.
4. In **Imports**, choose an account and preview recent items. If necessary, choose **Connect**, finish the Composio sign-in and check connections again. Each preview is an explicit read. You choose which records to keep.

| Source | What a preview requests |
| --- | --- |
| Outlook | Five recent inbox messages, including readable body text |
| Gmail | Ten recent inbox summaries, with snippets when available |
| Google Drive | Fifteen recent file names, timestamps and links |
| GitHub, Notion and Slack | Connection status only |

Discovery uses the host’s Codex app-server and its existing OAuth storage. It starts no model turn. Vesper keeps the latest inventory in process memory. This interface has fixed read actions and sign-in links. Discovered tools do not become callable by room agents. The demo disables the bridge. If your host lacks the required Codex or Composio methods, use a file export.

## Track subscriptions and budgets

**Usage** groups successful local calls by UTC month. It counts the planning and answer calls separately. Each agent shows the number of calls with complete input and output counts. A dash indicates missing data. Cached input is included once. Notes use no model. Calls outside Vesper, previous sessions, failed attempts and unreported tokens can leave gaps.

Choose **Edit** on a provider or **Add service** for another API. Enter recurring fees and metered charges in USD. A provider token total replaces its local subtotal for that month to avoid double counting. Keep unknown amounts blank. Fees, plans and budgets carry forward until changed. Enter zero for a cancelled fee. Charges and reported token totals apply only to their month. Budget indicators warn at 80% and at the limit. They do not block provider requests or change a subscription.

**Review statement** accepts a JSON array of up to 250 monthly records, at most 180 KB. Each service and month pair replaces that full record. Use the names ChatGPT, Claude, Gemini, Grok and Hermes to match local counters. If a bill combines several routes, record the fee just once. Example figures are fictional.

```json
[
  {"service":"Example API","month":"2026-12","plan":"Starter","fee":"12.00","spend":"2.50","tokens":34000,"budget":"25.00","allowance":50000}
]
```

## Work with a teammate

Configure private Tailscale access as described under [Data and access](#data-and-access). Keep the service bound to loopback and make sure only the trusted proxy can supply identity headers. Set `VESPER_TEAM=1` and restart. Membership is disabled in local mode. Demo membership changes are simulations.

1. Open **Team**, enter a project name and choose **Open board**. Review existing posts before granting access. A grant covers past and future posts on that board.
2. Enter the exact Tailscale login email, choose Reader or Contributor and confirm the grant. Share the displayed `/team` address with that person through your usual channel. They need access through the tailnet. Vesper sends no invitation.
3. Readers can view posts. Contributors can add notes under their login email. Owners can remove posts, change roles and revoke access. The latest 100 posts appear on refresh. Revocation applies on the next request and cannot recall previously viewed content.
4. To publish material, open **Library → file → Share excerpt**. Review the project and audience, then paste just the excerpt to share. The board stores the title and a separate copy of the text. Refiling a document never publishes it. Private rooms, raw sources, agent access, accounts, budgets and the device list stay owner-only.

## Continue from Telegram

Supply saved Markdown files from your own export process. For example, `design.md`, `design-history.md` and `design-posted.md` form three feeds inside one Design topic. Start entries with a level-two heading and put the latest last. See [sample feeds](example/lanes). Refresh reads the file again. **Continue in a room** reuses the topic room and attaches the selected feed to the next message. Replies stay in Vesper. There is no Telegram login, bot polling or outbound posting.

## Use assistants

The initial composer uses **Note**. Notes make no model request. Check the agent picker for local availability. Each configured agent uses the host's CLI. Install and sign in to a provider independently before enabling it. Verify plan coverage and turn off extra usage in the provider account. The workspace has no metered API fallback. A green dot cannot guarantee quota.

| Route | Configuration on the host |
| --- | --- |
| ChatGPT | Codex CLI with a ChatGPT login. The adapter checks login status and requests ephemeral read-only output. |
| Claude | Claude Code with a Pro or Max login. Print mode runs without tools or session persistence. |
| Gemini | Set absolute `VESPER_AGY_PATH` and `VESPER_AGY_SETTINGS` paths. Verify the CLI uses Gemini on your subscription, with [restricted settings](example/restricted-settings.json), then set `VESPER_GEMINI_SUBSCRIPTION=verified`. |
| Grok | Sign in to the Grok CLI with the subscription, verify access and set `VESPER_GROK_SUBSCRIPTION=verified`. API key authentication is disabled for this invocation. |
| Hermes | Set `VESPER_HERMES_CONTEXT` to the absolute path of a dedicated Markdown background file up to 32,000 bytes. Read-only Codex chat uses up to 8,000 characters. This does not launch a worker. |

Use **Handoff** to preview and copy a conversation to an external app and paste a reply back. Separate provider accounts do not automatically import conversations.

### What the model receives

- The active room includes previous messages and notes. Previously attached files contribute excerpts. Any agent used in this room may see them, including text originally generated by another agent.
- **Memory & tools** applies to one message. **Search memory** ranks overlapping text passages using BM25 on the host. It can read shared sources and the 500 most recent messages across other rooms. Relevant excerpts go to the chosen provider.
- **Let the agent look things up** permits one structured read-only lookup. A planning call sees the current request and chooses from memory, Telegram, skills, other rooms and the Tailscale device list. Vesper validates that choice before passing the result into the answer.
- Selecting an app sends the saved view directly with the next AI message. App snapshots are excluded from general retrieval. Skill attachments supply instruction text. They cannot execute scripts.
- Source chips reopen the evidence saved with a response. Newer turns include earlier answers, while raw retrieval results stay with their original turns. A long room can outgrow the prompt window. Save important decisions in a maintained record.

## Data and access

Keep this app on a trusted single-user host. Normal mode binds to loopback. Any local process with access to that address can read the workspace. Do not publish the address on the open internet.

For a shared installation behind a private Tailscale Serve proxy, configure `VESPER_MODE=tailscale`, `VESPER_ORIGIN` as the exact HTTPS origin without a trailing slash, and `VESPER_TAILSCALE_USER` as your exact login. The backend must remain on loopback with proxy headers disabled. Only use this on a trusted host where the proxy supplies the verified Tailscale login header. Configure the proxy separately. The template does not provision SSH, modify firewall rules or launch a remote service. Install from the browser menu on localhost or your private HTTPS origin.

The server keeps plaintext rooms, snapshots, imports, activity, billing records, board posts and membership in `workspace/runtime/vesper.db`. Use the SQLite backup API for a running instance. Run one server process per database. Unsent drafts and pending retry IDs live in browser storage. The service worker caches the interface only. Keep real data in ignored paths and keep credentials out of records. Pattern-based redaction cannot recognize every secret.

## Tests

Install `workspace/requirements-test.txt` in the same environment. Run `python -m pytest workspace/tests -ra` with that interpreter. The tests use temporary databases and fake providers. The main repository's `npm test` checks ledger parsing and archival.
