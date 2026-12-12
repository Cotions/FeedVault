"""FeedVault MCP server (stdio).

Wraps FeedVault's local HTTP API (docs/API.md) so an AI agent can search the
library, read people, and save and sort links. It only ever talks to
FeedVault on this machine: FEEDVAULT_URL (default http://127.0.0.1:3380)
must be http:// on a loopback host, or the server refuses to start.

No tool deletes anything, touches the trash, settings or scripts.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

DEFAULT_URL = "http://127.0.0.1:3380"
_HANDLE = re.compile(r"^@?[A-Za-z0-9._]{1,30}$")
TIMEOUT = 30
MAX_PEOPLE_QUERY = 200  # GET /api/people?q= (backend people.MAX_QUERY)
MAX_LINKS = 5000  # GET /api/links?limit= (backend links.MAX_LIMIT)
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


# ---------------------------------------------------------------------------
# HTTP


def base_url(value: str | None = None) -> str:
    """FEEDVAULT_URL checked: http on a loopback host, no path. Else ValueError."""
    raw = (value if value is not None else os.environ.get("FEEDVAULT_URL", "")).strip() or DEFAULT_URL
    u = urllib.parse.urlsplit(raw)
    if u.scheme != "http":
        raise ValueError(f"FEEDVAULT_URL must be http://, got {raw!r}")
    if u.username or u.password:
        raise ValueError("FEEDVAULT_URL must not carry a user name or password")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError("FEEDVAULT_URL must be only a scheme, host and port")
    host = u.hostname or ""
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            raise ValueError(f"FEEDVAULT_URL must be a loopback host (localhost, 127.0.0.1, ::1), got {host!r}") from None
        if not ip.is_loopback:
            raise ValueError(f"FEEDVAULT_URL must be a loopback host, got {host!r}")
    try:
        port = u.port
    except ValueError:
        raise ValueError(f"FEEDVAULT_URL has a bad port: {raw!r}") from None
    netloc = f"[{host}]" if ":" in host else host
    return f"http://{netloc}:{port or 80}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never follow one off to another host
        return None


# No proxy (an http_proxy in the environment must not see the requests) and
# no redirects: every request goes straight to FeedVault on this machine.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class ApiError(Exception):
    def __init__(self, status: int, body: Any):
        self.status = status
        self.body = body
        msg = body.get("error") if isinstance(body, dict) else None
        super().__init__(f"FeedVault answered {status}: {msg or body}")


def api(method: str, path: str, params: dict | None = None, body: Any = None) -> Any:
    """One request to FeedVault's API; the JSON answer, or ApiError for >= 400."""
    base = base_url()
    if params:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        if clean:
            path += "?" + urllib.parse.urlencode(clean)
    data = None
    headers = {"X-FeedVault": "1", "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with _opener.open(req, timeout=TIMEOUT) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    except urllib.error.URLError as e:
        raise ToolError(f"FeedVault is not reachable at {base} ({e.reason}). Is it running?") from None
    try:
        out = json.loads(raw) if raw else None
    except ValueError:
        out = raw.decode(errors="replace")[:300]
    if status >= 300:
        raise ApiError(status, out)
    return out


def call(method: str, path: str, params: dict | None = None, body: Any = None) -> Any:
    """api(), with an error answer turned into a tool error."""
    try:
        return api(method, path, params, body)
    except ApiError as e:
        raise ToolError(str(e)) from None


def seg(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


# ---------------------------------------------------------------------------
# Trimming: compact objects, never the raw person with its account objects


def _pick(d: dict | None, keys: tuple[str, ...]) -> dict:
    return {k: d.get(k) for k in keys} if d else {}


def post_summary(p: dict) -> dict:
    out = _pick(p, ("id", "platform", "url", "kind", "posted_at", "media_count", "tags"))
    a = p.get("author") or {}
    out["author"] = a.get("handle") or a.get("name") or a.get("id")
    text = p.get("text") or ""
    out["text"] = text if len(text) <= 300 else text[:300] + "…"
    return out


def full_post(p: dict) -> dict:
    out = post_summary(p)
    out["text"] = p.get("text") or ""
    out["author"] = _pick(p.get("author"), ("id", "handle", "name"))
    out.update(_pick(p, ("saved_at", "stats", "location", "album", "hashtags", "missing", "decision")))
    out["collections"] = [c.get("name") for c in p.get("collections") or []]
    out["media"] = [_pick(m, ("idx", "kind", "url", "missing")) for m in p.get("media") or []]
    out["tool"] = (p.get("source") or {}).get("tool")
    return out


def account_brief(a: dict) -> dict:
    out = _pick(a, ("platform", "id", "handle", "url", "count"))
    old = [h.get("handle") for h in a.get("handles") or [] if h.get("handle") and h.get("handle") != a.get("handle")]
    if old:
        out["old_handles"] = old
    return out


def handles_by_platform(person: dict) -> dict:
    out: dict[str, list[str]] = {}
    for a in person.get("accounts") or []:
        h = a.get("handle") or a.get("id")
        if h:
            out.setdefault(a.get("platform") or "?", []).append(h)
    return out


def person_brief(p: dict) -> dict:
    out = _pick(p, ("id", "name", "aliases", "count"))
    out["accounts"] = handles_by_platform(p)
    return out


def link_brief(link: dict) -> dict:
    out = _pick(link, ("id", "url", "title", "site", "kind"))
    out["people"] = [_pick(x, ("id", "name")) for x in link.get("people") or []]
    if link.get("download_at"):
        out["download"] = "done" if link.get("downloaded_at") else "todo"
    if link.get("notes"):
        out["notes"] = link["notes"]
    return out


def job_brief(j: dict) -> dict:
    out = _pick(j, ("id", "kind", "label", "state", "message", "created_at", "ended_at"))
    src = (j.get("params") or {}).get("source")
    if src is not None:
        out["source"] = src
    return out


def person_id(person: int | str) -> int:
    """A person id, or a name or alias looked up (exactly, any case)."""
    if isinstance(person, bool):
        raise ToolError("person must be an id or a name")
    if isinstance(person, int):
        return person
    text = str(person).strip()
    if text.isdigit():
        return int(text)
    want = text.lower()
    # q narrows the list server-side (every word of the name is in a match); the exact name or alias is picked here.
    params = {"q": text} if len(text) <= MAX_PEOPLE_QUERY else None
    found = [p for p in call("GET", "/api/people", params) or []
             if want in [(p.get("name") or "").lower(), *[a.lower() for a in p.get("aliases") or []]]]
    if len(found) != 1:
        raise ToolError(f"no person named {text!r}" if not found else f"{len(found)} people named {text!r}: use an id")
    return found[0]["id"]


# ---------------------------------------------------------------------------
# Tools

mcp = MCPServer(
    "feedvault",
    instructions=(
        "FeedVault is the user's local archive of downloaded social media posts, "
        "with people (creators, each with accounts on several platforms) and saved links. "
        "Ids from list_people and list_links are what the other tools take."
    ),
)


@mcp.tool(annotations=READ)
def search_posts(q: str = "", person: int | str | None = None, platform: str | None = None, limit: int = 20) -> dict:
    """Search posts by caption, author or tags. person: id or name; platform: instagram, twitter, tiktok, youtube…
    Newest first. limit 1-100."""
    params = {"q": q, "platform": platform, "limit": max(1, min(int(limit), 100))}
    if person is not None and person != "":
        params["person"] = person_id(person)
    r = call("GET", "/api/posts", params)
    return {"total": r.get("total"), "posts": [post_summary(p) for p in r.get("posts") or []]}


@mcp.tool(annotations=READ)
def get_post(id: str) -> dict:
    """One post in full (caption, media, collections). id: "<platform>:<post_id>" as search_posts gives it."""
    platform, sep, post_id = id.partition(":")
    if not sep or not platform or not post_id:
        raise ToolError('id must be "<platform>:<post_id>"')
    return full_post(call("GET", f"/api/posts/{seg(platform)}/{seg(post_id)}"))


@mcp.tool(annotations=READ)
def list_people(q: str = "") -> list:
    """People (creators), by name: id, name, aliases, post count, account handles per platform.
    q filters by name, alias, any handle (old ones too) or account name, gender, country code or label:
    every word must appear, case-insensitive."""
    q = q.strip()
    if len(q) > MAX_PEOPLE_QUERY:
        raise ToolError(f"q must be at most {MAX_PEOPLE_QUERY} characters")
    return [person_brief(p) for p in call("GET", "/api/people", {"q": q}) or []]


@mcp.tool(annotations=READ)
def get_person(id: int | str) -> dict:
    """One person: details, accounts (handles, old handles, post counts) and their saved links. id or name."""
    p = call("GET", f"/api/people/{seg(person_id(id))}")
    out = _pick(p, ("id", "name", "aliases", "notes", "gender", "country", "labels", "rating",
                    "count", "newest", "no_sync"))
    out["accounts"] = [account_brief(a) for a in p.get("accounts") or []]
    out["links"] = [link_brief(x) for x in p.get("links") or []]
    return out


@mcp.tool(annotations=READ)
def list_links(person: int | str | None = None, q: str = "", site: str = "", download: str = "",
               limit: int = 200, offset: int = 0) -> dict:
    """Saved links. person: id, name, "none" (unsorted: no one's) or "any". q matches URL, title or notes;
    site e.g. "patreon.com"; download: todo, done, all or none. Newest first (a person's own order with person).
    limit 1-5000 and offset page through them; total is how many match."""
    params: dict[str, Any] = {"q": q, "site": site, "download": download,
                              "limit": max(1, min(int(limit), MAX_LINKS)), "offset": max(0, int(offset)) or None}
    if person is not None and person != "":
        params["person"] = person if str(person).lower() in ("none", "any") else person_id(person)
    r = call("GET", "/api/links", params)
    links = r.get("links") or []
    total = r.get("matched", len(links))
    return {"total": total, "links": [link_brief(x) for x in links[:params["limit"]]]}


@mcp.tool(annotations=WRITE)
def add_links(urls: list[str], person: int | str | None = None, download: bool = False) -> dict:
    """Save links (bookmarks; FeedVault never fetches them), to a person (id or name) or to no one (unsorted).
    download: mark them to download by another app. A URL saved already is reported with whose it is, unchanged."""
    if not urls:
        raise ToolError("urls is empty")
    pid = person_id(person) if person is not None and person != "" else None
    saved, already, failed = [], [], []
    for url in urls:
        body: dict[str, Any] = {"url": url, "download": bool(download)}
        if pid is not None:
            body["person"] = pid
        try:
            r = api("POST", "/api/links", body=body)
            saved.append(link_brief(r["link"]))
        except ApiError as e:
            b = e.body if isinstance(e.body, dict) else {}
            if e.status == 409:
                link = b.get("link") or {}
                already.append({"url": url, "id": b.get("id"),
                                "people": [_pick(x, ("id", "name")) for x in link.get("people") or []]})
            else:
                failed.append({"url": url, "error": b.get("error") or str(e)})
    return {"saved": saved, "already_saved": already, "failed": failed}


@mcp.tool(annotations=WRITE)
def assign_links(ids: list[int], person: int | str | None = None, people: list[int | str] | None = None,
                 only_if_unsorted: bool = True) -> dict:
    """Give links to one person, or to several (people), in place of their current people.
    only_if_unsorted (default true): only links of no one move; the others are listed in skipped."""
    if not ids:
        raise ToolError("ids is empty")
    if (person is None) == (people is None):
        raise ToolError("give person or people, not both")
    body: dict[str, Any] = {"ids": ids}
    if people is not None:
        body["people"] = [person_id(p) for p in people]
    else:
        body["person"] = person_id(person)
    if only_if_unsorted:
        body["if_person"] = None
    r = call("POST", "/api/links/assign", body=body)
    return {"moved": r.get("moved"), "skipped": r.get("skipped") or [],
            "links": [link_brief(x) for x in r.get("links") or []]}


@mcp.tool(annotations=WRITE)
def create_person(name: str) -> dict:
    """Create a person (1-64 characters, unique in any case). Returns the new person."""
    r = call("POST", "/api/people", body={"name": name})
    return person_brief(r["person"])


@mcp.tool(annotations=WRITE)
def add_profile(person: int | str, url: str) -> dict:
    """Add a profile link (or an Instagram name) to a person as a source. Nothing downloads until a sync.
    person: id or name."""
    body: dict[str, Any] = {"target": url.strip(), "person": person_id(person)}
    if _HANDLE.match(body["target"]) and (body["target"].startswith("@") or "." not in body["target"]):
        body["tool"] = "instaloader"  # a bare name is an Instagram profile, as the dashboard reads it
    s = call("POST", "/api/sources", body=body)["source"]
    out = _pick(s, ("id", "tool", "platform", "target", "url", "folder", "profile_only"))
    out["person"] = _pick(s.get("person"), ("id", "name")) or None
    return out


@mcp.tool(annotations=WRITE)
def sync_person(id: int | str) -> dict:
    """Queue a sync (download of new posts) of each of a person's sources. id or name. Follow with list_jobs."""
    r = call("POST", f"/api/people/{seg(person_id(id))}/sync")
    return {"sources": r.get("sources"), "jobs": [job_brief(j) for j in r.get("jobs") or []],
            "skipped": r.get("skipped"), "errors": r.get("errors") or [],
            "not_synced": r.get("not_synced"), "profile_only": r.get("profile_only")}


@mcp.tool(annotations=READ)
def list_jobs(limit: int = 20) -> dict:
    """Running, queued and recent jobs (syncs, saves), newest first, plus the unsorted-link and new-post counts."""
    r = call("GET", "/api/jobs")
    jobs = r.get("jobs") or []
    return {"running": r.get("running"), "queued": r.get("queued"),
            "jobs": [job_brief(j) for j in jobs[:max(1, min(int(limit), 100))]],
            "new_posts": r.get("new"), "unsorted_links": r.get("unsorted_links"),
            "download_links": r.get("download_links")}


@mcp.tool(annotations=READ)
def library_stats() -> dict:
    """Totals: posts, media, accounts, bytes, missing files, by platform and by kind."""
    return call("GET", "/api/stats")


@mcp.tool(annotations=READ)
def list_profile_effects() -> dict:
    """List profile banner effects: built-in ids, saved custom effects (summaries), default effect, and per-person picks."""
    r = call("GET", "/api/profile-effects")
    base = base_url()
    custom = [
        {
            "id": e.get("id"),
            "name": e.get("name"),
            "hint": e.get("hint", ""),
            "preview_url": f"{base}/api/profile-effects/preview/{seg(e.get('id', ''))}",
        }
        for e in (r.get("custom") or [])
    ]
    return {
        "enabled": r.get("enabled", True),
        "default_effect": r.get("fallback", "celestial"),
        "builtins": ["celestial", "aurora", "stardust"],
        "custom": custom,
        "artists": r.get("artists") or {},
    }


@mcp.tool(annotations=READ)
def get_profile_effect(id: str) -> dict:
    """Read the full HTML, CSS, and JS source of a saved custom profile effect, plus its live preview URL."""
    r = call("GET", "/api/profile-effects")
    for e in r.get("custom") or []:
        if e.get("id") == id:
            return {
                **e,
                "preview_url": f"{base_url()}/api/profile-effects/preview/{seg(id)}",
            }
    raise ToolError(f"Custom profile effect {id!r} not found")


@mcp.tool(annotations=WRITE)
def save_profile_effect(
    name: str,
    html: str = "",
    css: str = "",
    js: str = "",
    hint: str = "",
    id: str | None = None,
) -> dict:
    """Create or update a custom profile banner effect (HTML, CSS, JS tabs).

    The effect runs inside a transparent sandboxed overlay over a creator's banner.
    CSS inherits theme variables (--accent, --accent-rgb, --glow, --glow-rgb, --bg, --text).
    JS receives `ctx` with: root, w, h, avoid ({x1, x2, y1, y2}), seed, rng(seed?), starPath(size), reducedMotion, onCleanup(fn).
    Returns the saved effect and a live `preview_url` (supports ?w=, ?h=, ?seed= query params) for visual inspection.
    """
    payload: dict[str, Any] = {"name": name, "hint": hint, "html": html, "css": css, "js": js}
    if id:
        payload["id"] = id
    r = call("POST", "/api/profile-effects/custom", body=payload)
    eff = r.get("effect") or {}
    eid = eff.get("id", "")
    return {
        "effect": eff,
        "preview_url": f"{base_url()}/api/profile-effects/preview/{seg(eid)}" if eid else None,
    }


@mcp.tool(annotations=WRITE)
def set_profile_effect(
    effect_id: str | None = None,
    person: int | str | None = None,
    as_default: bool = False,
    enabled: bool | None = None,
) -> dict:
    """Assign a profile effect to a person (by id or name), set the default effect, or toggle profile effects on/off.

    Pass effect_id="none" to disable for that person/default, or effect_id=None with person to reset them to follow default.
    """
    patch: dict[str, Any] = {}
    if enabled is not None:
        patch["enabled"] = bool(enabled)
    if as_default and effect_id:
        patch["fallback"] = effect_id
    if person is not None:
        pid = person_id(person)
        patch["artist"] = str(pid)
        patch["effect"] = effect_id
    if not patch:
        raise ToolError("Provide at least one of person, as_default+effect_id, or enabled")
    r = call("PUT", "/api/profile-effects", body=patch)
    state = r.get("state") or {}
    return {
        "enabled": state.get("enabled"),
        "default_effect": state.get("fallback"),
        "artists": state.get("artists"),
    }


@mcp.tool(annotations=READ)
def list_backgrounds() -> dict:
    """List full-app backgrounds: built-in ids, saved custom backgrounds, and the currently active background."""
    r = call("GET", "/api/profile-effects")
    base = base_url()
    custom = [
        {
            "id": b.get("id"),
            "name": b.get("name"),
            "hint": b.get("hint", ""),
            "preview_url": f"{base}/api/profile-effects/backgrounds/preview/{seg(b.get('id', ''))}",
        }
        for b in (r.get("custom_backgrounds") or [])
    ]
    return {
        "active_background": r.get("background", "cyber-rain"),
        "builtins": ["cyber-rain", "grid-pulse", "ambient-orbs", "starfield", "none"],
        "custom": custom,
    }


@mcp.tool(annotations=READ)
def get_background(id: str) -> dict:
    """Read the full HTML, CSS, and JS source of a saved custom app background, plus its live preview URL."""
    r = call("GET", "/api/profile-effects")
    for b in r.get("custom_backgrounds") or []:
        if b.get("id") == id:
            return {
                **b,
                "preview_url": f"{base_url()}/api/profile-effects/backgrounds/preview/{seg(id)}",
            }
    raise ToolError(f"Custom background {id!r} not found")


@mcp.tool(annotations=WRITE)
def save_background(
    name: str,
    html: str = "",
    css: str = "",
    js: str = "",
    hint: str = "",
    id: str | None = None,
    activate: bool = False,
) -> dict:
    """Create or update a custom full-app background (HTML, CSS, JS tabs).

    Renders behind the entire app UI in a transparent sandboxed overlay.
    Pass activate=True to switch the live app background to it immediately.
    Returns the saved background and a live `preview_url` (supports ?w=&h=).
    """
    payload: dict[str, Any] = {
        "name": name, "hint": hint, "html": html, "css": css, "js": js, "activate": bool(activate),
    }
    if id:
        payload["id"] = id
    r = call("POST", "/api/profile-effects/backgrounds", body=payload)
    bg = r.get("background") or {}
    bid = bg.get("id", "")
    return {
        "background": bg,
        "active_background": (r.get("state") or {}).get("background"),
        "preview_url": f"{base_url()}/api/profile-effects/backgrounds/preview/{seg(bid)}" if bid else None,
    }


@mcp.tool(annotations=WRITE)
def set_background(background_id: str) -> dict:
    """Switch the active app background on the fly ('cyber-rain', 'grid-pulse', 'ambient-orbs', 'starfield', 'none', or a custom id)."""
    r = call("PUT", "/api/profile-effects", body={"background": background_id})
    state = r.get("state") or {}
    return {"active_background": state.get("background")}


def main() -> None:
    try:
        base_url()  # refuse a non-loopback FEEDVAULT_URL before serving anything
    except ValueError as e:
        raise SystemExit(f"feedvault-mcp: {e}") from None
    mcp.run("stdio")


if __name__ == "__main__":
    main()
