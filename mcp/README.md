# FeedVault MCP server

A small [MCP](https://modelcontextprotocol.io) server that lets an AI agent
(Claude Code, Claude Desktop, any MCP client) work with your FeedVault
library: search posts, read people and their accounts, save links and sort
them to the right person, add a profile, start a sync.

It runs on your machine over stdio and only wraps FeedVault's own HTTP API
(`docs/API.md`). It talks to FeedVault on this machine only: `FEEDVAULT_URL`
(default `http://127.0.0.1:3380`) must be `http://` on a loopback host
(`localhost`, `127.0.0.1`, `[::1]`), or it refuses to start. It uses no proxy
and follows no redirect. FeedVault must be running; the server never starts
it.

There are no tools to delete anything, to empty or restore the trash, to
change settings or to run scripts.

## Install

Needs Python 3.10 or newer. `run.sh` makes `mcp/venv` on its first run and
installs `mcp/requirements.txt` into it (the official `mcp` Python SDK); the
backend's dependencies are not touched. It installs again when
`requirements.txt` changes.

### Claude Code

```sh
claude mcp add feedvault -- /path/to/FeedVault/mcp/run.sh
```

Add `--scope user` to have it in every project. Another port:

```sh
claude mcp add feedvault -e FEEDVAULT_URL=http://127.0.0.1:3390 -- /path/to/FeedVault/mcp/run.sh
```

### Other clients

Any client that starts a stdio server takes the same command. For example
Claude Desktop's `claude_desktop_config.json`, or a project's `.mcp.json`:

```json
{
  "mcpServers": {
    "feedvault": {
      "command": "/path/to/FeedVault/mcp/run.sh",
      "env": { "FEEDVAULT_URL": "http://127.0.0.1:3380" }
    }
  }
}
```

The first start installs the SDK, so it can take a little longer; run
`mcp/run.sh </dev/null` once beforehand to do it ahead of time.

## Tools

Answers are compact JSON with trimmed fields. Wherever a tool takes a
person, it takes an id or an exact name or alias (any case).

| Tool | What it does | API |
|---|---|---|
| `search_posts(q, person?, platform?, limit=20)` | posts matching a search, newest first (at most 100) | `GET /api/posts` |
| `get_post(id)` | one post in full; `id` is `<platform>:<post_id>` | `GET /api/posts/<platform>/<post_id>` |
| `list_people(q?)` | id, name, aliases, post count, handles per platform; `q` matches names, aliases, handles (old ones too), account names, labels: every word, any case | `GET /api/people?q=` |
| `get_person(id)` | a person's details, accounts (old handles too) and links | `GET /api/people/<id>` |
| `list_links(person?, q?, site?, download?, limit=200, offset=0)` | saved links, a page at a time (`total`: how many match); `person` an id, a name, `none` (unsorted) or `any`; `download` `todo`, `done`, `all` or `none` | `GET /api/links?offset=&limit=` |
| `add_links(urls, person?, download=false)` | saves links to a person or to no one; one saved already is reported as such, with whose it is, and left alone | `POST /api/links` |
| `assign_links(ids, person or people, only_if_unsorted=true)` | gives links to a person (or several); by default only links of no one move, the others are listed in `skipped` | `POST /api/links/assign` |
| `create_person(name)` | a new person | `POST /api/people` |
| `add_profile(person, url)` | a profile link (or an Instagram name) added to a person as a source; nothing downloads until a sync | `POST /api/sources` |
| `sync_person(id)` | queues a sync of each of the person's sources | `POST /api/people/<id>/sync` |
| `list_jobs(limit=20)` | running, queued and recent jobs, and the unsorted-link count | `GET /api/jobs` |
| `library_stats()` | totals by platform and kind | `GET /api/stats` |
| `list_profile_effects()` | built-in & saved custom profile banner effects, default effect, and per-person picks | `GET /api/profile-effects` |
| `get_profile_effect(id)` | full HTML, CSS, and JS of a custom profile effect + live `preview_url` | `GET /api/profile-effects` |
| `save_profile_effect(name, html?, css?, js?, hint?, id?)` | create or update a custom profile effect; returns a live `preview_url` | `POST /api/profile-effects/custom` |
| `set_profile_effect(effect_id?, person?, as_default?, enabled?)` | assign an effect to a person, set the default, or toggle effects on/off | `PUT /api/profile-effects` |
| `list_backgrounds()` | built-in & custom full-app backgrounds and the active background | `GET /api/profile-effects` |
| `get_background(id)` | full HTML, CSS, and JS of a custom background + live `preview_url` | `GET /api/profile-effects` |
| `save_background(name, html?, css?, js?, hint?, id?, activate?)` | create or update a custom app background (optionally activating it live) | `POST /api/profile-effects/backgrounds` |
| `set_background(background_id)` | switch the active app background on the fly | `PUT /api/profile-effects` |

## Without the MCP server

The `feedvault-sort-links` Claude Code skill does not need this server: it
calls the same API with `curl`, and still works on its own. With the server
installed, an agent can sort links through `list_links`, `list_people` and
`assign_links` instead.

For profile effects and app backgrounds, any agent with HTTP access can also
fetch `GET /api/profile-effects/agent` directly for a self-describing JSON guide
to all endpoints, the `ctx` runtime API, theme CSS variables, live preview URLs,
and current state.

## Tests

```sh
mcp/venv/bin/pip install -r mcp/requirements-dev.txt
cd mcp && venv/bin/python -m pytest -q tests
```

They run each tool against a fake FeedVault on `127.0.0.1` (a free port) and
check the request it sends, and the loopback-only guard. No real FeedVault,
nothing beyond this machine. CI runs them in the `mcp` job.
