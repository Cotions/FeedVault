"""Custom profile effects storage and live preview HTML builder.

Stores user- and agent-created profile banner effects in ``profile_effects.json``
inside the active profile's data directory so both the dashboard's CodePen-style
Studio and the MCP server share the exact same effects and assignments.
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import secrets
import tempfile
import threading
import time
from typing import Any

import config

DEFAULT_EFFECT = "celestial"
DEFAULT_BACKGROUND = "cyber-rain"
MAX_CODE_LEN = 200_000
MAX_CUSTOM = 100
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

_lock = threading.Lock()


def _path() -> str:
    return os.path.join(config.load()["data_directory"], "profile_effects.json")


def shared_styles_dir() -> str:
    override = os.environ.get("VLT_STYLES_DIR")
    if override:
        return os.path.expanduser(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = os.path.expanduser(xdg) if xdg else os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "vlt", "styles")


def _shared_styles_path() -> str:
    return os.path.join(shared_styles_dir(), "custom_styles.json")


def _atomic_write_json(path: str, payload: dict[str, Any], prefix: str) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _merge_custom(shared: list[dict[str, Any]], legacy: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not legacy:
        return shared
    seen = {item["id"] for item in shared}
    merged = list(shared)
    for item in legacy:
        if item["id"] not in seen:
            seen.add(item["id"])
            merged.append(item)
    return merged[:MAX_CUSTOM]


def _empty() -> dict[str, Any]:
    return {
        "enabled": True,
        "fallback": DEFAULT_EFFECT,
        "artists": {},
        "custom": [],
        "background": DEFAULT_BACKGROUND,
        "custom_backgrounds": [],
    }


def _clean_custom(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id") or "").strip()
        if not eid or eid in seen or not _ID_RE.match(eid):
            continue
        seen.add(eid)
        out.append({
            "id": eid,
            "name": str(item.get("name") or "Untitled effect").strip()[:40] or "Untitled effect",
            "hint": str(item.get("hint") or "").strip()[:120],
            "html": str(item.get("html") or "")[:MAX_CODE_LEN],
            "css": str(item.get("css") or "")[:MAX_CODE_LEN],
            "js": str(item.get("js") or "")[:MAX_CODE_LEN],
            "custom": True,
        })
    return out[:MAX_CUSTOM]


def load() -> dict[str, Any]:
    with _lock:
        return _load_unlocked()


def _save_unlocked(state: dict[str, Any]) -> None:
    _atomic_write_json(
        _shared_styles_path(),
        {
            "custom": state["custom"],
            "custom_backgrounds": state["custom_backgrounds"],
        },
        prefix=".custom_styles.",
    )
    _atomic_write_json(
        _path(),
        {
            "enabled": state["enabled"],
            "fallback": state["fallback"],
            "artists": state["artists"],
            "background": state["background"],
        },
        prefix=".profile_effects.",
    )


def update_prefs(patch: dict[str, Any]) -> dict[str, Any]:
    """Update enabled, fallback, artists map, or a single {artist, effect} entry."""
    with _lock:
        cur = _load_unlocked()
        if "enabled" in patch and isinstance(patch["enabled"], bool):
            cur["enabled"] = patch["enabled"]
        if "fallback" in patch and isinstance(patch["fallback"], str) and patch["fallback"].strip():
            cur["fallback"] = patch["fallback"].strip()[:64]
        if "background" in patch and isinstance(patch["background"], str) and patch["background"].strip():
            cur["background"] = patch["background"].strip()[:64]
        if "artists" in patch and isinstance(patch["artists"], dict):
            cur["artists"] = {
                str(k): str(v)
                for k, v in patch["artists"].items()
                if isinstance(v, str) and v.strip()
            }
        if "artist" in patch:
            key = str(patch["artist"])
            val = patch.get("effect")
            if val is None or val == "":
                cur["artists"].pop(key, None)
            elif isinstance(val, str):
                cur["artists"][key] = val.strip()[:64]
        _save_unlocked(cur)
        return cur


def _load_unlocked() -> dict[str, Any]:
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    try:
        with open(_shared_styles_path(), "r", encoding="utf-8") as f:
            shared_raw = json.load(f)
    except (OSError, ValueError):
        shared_raw = {}
    if not isinstance(shared_raw, dict):
        shared_raw = {}

    artists_raw = raw.get("artists")
    artists = (
        {str(k): str(v) for k, v in artists_raw.items() if isinstance(v, str) and v}
        if isinstance(artists_raw, dict)
        else {}
    )
    fallback = raw.get("fallback")
    if not isinstance(fallback, str) or not fallback:
        fallback = DEFAULT_EFFECT
    background = raw.get("background")
    if not isinstance(background, str) or not background:
        background = DEFAULT_BACKGROUND

    shared_custom = _clean_custom(shared_raw.get("custom"))
    shared_bgs = _clean_custom(shared_raw.get("custom_backgrounds"))
    legacy_custom = _clean_custom(raw.get("custom"))
    legacy_bgs = _clean_custom(raw.get("custom_backgrounds"))
    custom = _merge_custom(shared_custom, legacy_custom)
    custom_bgs = _merge_custom(shared_bgs, legacy_bgs)

    if len(custom) != len(shared_custom) or len(custom_bgs) != len(shared_bgs):
        try:
            _atomic_write_json(
                _shared_styles_path(),
                {"custom": custom, "custom_backgrounds": custom_bgs},
                prefix=".custom_styles.",
            )
        except OSError:
            pass

    return {
        "enabled": raw.get("enabled", True) is not False,
        "fallback": fallback,
        "artists": artists,
        "custom": custom,
        "background": background,
        "custom_backgrounds": custom_bgs,
    }


def save_custom(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create or update a custom profile effect. Returns (effect, full_state)."""
    name = str(body.get("name") or "").strip()[:40] or "Untitled effect"
    hint = str(body.get("hint") or "").strip()[:120]
    html = str(body.get("html") or "")
    css = str(body.get("css") or "")
    js = str(body.get("js") or "")
    if len(html) > MAX_CODE_LEN or len(css) > MAX_CODE_LEN or len(js) > MAX_CODE_LEN:
        raise ValueError(f"Each code tab must be at most {MAX_CODE_LEN} characters")

    raw_id = body.get("id")
    if raw_id is not None and str(raw_id).strip():
        eid = str(raw_id).strip()
        if not _ID_RE.match(eid):
            raise ValueError("Effect id may only contain letters, digits, hyphens, and underscores")
    else:
        eid = f"custom-{int(time.time()):x}-{secrets.token_hex(2)}"

    item = {
        "id": eid,
        "name": name,
        "hint": hint,
        "html": html,
        "css": css,
        "js": js,
        "custom": True,
    }
    with _lock:
        cur = _load_unlocked()
        exists = any(e["id"] == eid for e in cur["custom"])
        if exists:
            cur["custom"] = [item if e["id"] == eid else e for e in cur["custom"]]
        else:
            if len(cur["custom"]) >= MAX_CUSTOM:
                raise ValueError(f"At most {MAX_CUSTOM} custom effects are allowed")
            cur["custom"].append(item)
        _save_unlocked(cur)
        return item, cur


def delete_custom(eid: str) -> dict[str, Any]:
    with _lock:
        cur = _load_unlocked()
        cur["custom"] = [e for e in cur["custom"] if e["id"] != eid]
        cur["artists"] = {k: v for k, v in cur["artists"].items() if v != eid}
        if cur["fallback"] == eid:
            cur["fallback"] = DEFAULT_EFFECT
        _save_unlocked(cur)
        return cur


def get_custom(eid: str) -> dict[str, Any] | None:
    state = load()
    return next((e for e in state["custom"] if e["id"] == eid), None)


def save_custom_background(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create or update a custom app background. Returns (bg, full_state)."""
    name = str(body.get("name") or "").strip()[:40] or "Untitled background"
    hint = str(body.get("hint") or "").strip()[:120]
    html = str(body.get("html") or "")
    css = str(body.get("css") or "")
    js = str(body.get("js") or "")
    if len(html) > MAX_CODE_LEN or len(css) > MAX_CODE_LEN or len(js) > MAX_CODE_LEN:
        raise ValueError(f"Each code tab must be at most {MAX_CODE_LEN} characters")

    raw_id = body.get("id")
    if raw_id is not None and str(raw_id).strip():
        bid = str(raw_id).strip()
        if not _ID_RE.match(bid):
            raise ValueError("Background id may only contain letters, digits, hyphens, and underscores")
    else:
        bid = f"custom-bg-{int(time.time()):x}-{secrets.token_hex(2)}"

    item = {
        "id": bid,
        "name": name,
        "hint": hint,
        "html": html,
        "css": css,
        "js": js,
        "custom": True,
    }
    with _lock:
        cur = _load_unlocked()
        bgs = cur["custom_backgrounds"]
        exists = any(b["id"] == bid for b in bgs)
        if exists:
            cur["custom_backgrounds"] = [item if b["id"] == bid else b for b in bgs]
        else:
            if len(bgs) >= MAX_CUSTOM:
                raise ValueError(f"At most {MAX_CUSTOM} custom backgrounds are allowed")
            cur["custom_backgrounds"].append(item)
        if body.get("activate") is True:
            cur["background"] = bid
        _save_unlocked(cur)
        return item, cur


def delete_custom_background(bid: str) -> dict[str, Any]:
    with _lock:
        cur = _load_unlocked()
        cur["custom_backgrounds"] = [b for b in cur["custom_backgrounds"] if b["id"] != bid]
        if cur["background"] == bid:
            cur["background"] = DEFAULT_BACKGROUND
        _save_unlocked(cur)
        return cur


def get_custom_background(bid: str) -> dict[str, Any] | None:
    state = load()
    return next((b for b in state["custom_backgrounds"] if b["id"] == bid), None)


def render_background_preview_html(bg: dict[str, Any], w: int = 960, h: int = 540) -> str:
    """Self-contained HTML preview of a custom background behind a mock app shell."""
    w = max(320, min(int(w), 1600))
    h = max(240, min(int(h), 1000))
    init_json = _script_json({"w": w, "h": h, "avoid": None, "seed": "app-bg"})
    safe_css = _escape_close(bg.get("css", ""), "style")
    safe_js = _escape_close(bg.get("js", ""), "script")
    user_html = bg.get("html", "")
    title = _html.escape(bg.get("name", "Background Preview"))

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{title} — Background Preview</title>
<style>
  :root {{
    --bg: #0c0e14; --surface: #131620; --surface-2: #1a1e2b;
    --border: #252b3b; --edge: #32394e;
    --text: #eef1f7; --text-dim: #b4bcd0; --muted: #7c859e;
    --accent: #7c6cf6; --accent-hover: #9082ff; --accent-rgb: 124, 108, 246;
    --glow: #9f93ff; --glow-rgb: 159, 147, 255;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px; min-height: 100vh;
    background: #06080c; color: var(--text);
    font-family: system-ui, -apple-system, sans-serif;
    display: flex; align-items: flex-start; justify-content: center;
  }}
  .stage {{
    position: relative; width: {w}px; height: {h}px;
    border-radius: 12px; border: 1px solid var(--border); overflow: hidden;
    background: var(--bg); display: flex; flex-direction: column;
  }}
  #root {{ position: absolute; inset: 0; z-index: 0; pointer-events: none; overflow: hidden; }}
  .mock-header {{
    position: relative; z-index: 2; height: 46px; padding: 0 16px;
    background: rgba(19, 22, 32, 0.84); border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: 14px; font-weight: 700;
  }}
  .mock-body {{ position: relative; z-index: 2; flex: 1; display: flex; min-height: 0; }}
  .mock-side {{
    width: 150px; padding: 14px 10px; background: rgba(19, 22, 32, 0.72);
    border-right: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px;
  }}
  .mock-nav {{ height: 24px; border-radius: 6px; background: rgba(255, 255, 255, 0.05); }}
  .mock-nav.on {{ background: rgba(var(--accent-rgb), 0.24); }}
  .mock-main {{ flex: 1; padding: 16px; display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; align-content: start; }}
  .mock-card {{
    height: 110px; border-radius: 10px;
    background: rgba(19, 22, 32, 0.78); border: 1px solid var(--border);
  }}
</style>
<style>{safe_css}</style>
</head>
<body>
  <div class="stage">
    <div id="root">{user_html}</div>
    <div class="mock-header"><span>{title}</span></div>
    <div class="mock-body">
      <div class="mock-side"><div class="mock-nav on"></div><div class="mock-nav"></div><div class="mock-nav"></div></div>
      <div class="mock-main"><div class="mock-card"></div><div class="mock-card"></div><div class="mock-card"></div><div class="mock-card"></div><div class="mock-card"></div><div class="mock-card"></div></div>
    </div>
  </div>
<script>
(function () {{
  var INIT = {init_json};
  function rng(str) {{
    var s = 1, src = str == null ? INIT.seed : String(str);
    for (var i = 0; i < src.length; i++) s = (s * 31 + src.charCodeAt(i)) % 2147483647 || 1;
    return function () {{ return (s = (s * 16807) % 2147483647) / 2147483647; }};
  }}
  function starPath(s) {{
    var k = s * 0.12;
    return "M0 " + (-s) + "C" + k + " " + (-k) + " " + k + " " + (-k) + " " + s + " 0C" + k + " " + k + " " + k + " " + k + " 0 " + s + "C" + (-k) + " " + k + " " + (-k) + " " + k + " " + (-s) + " 0C" + (-k) + " " + (-k) + " " + (-k) + " " + (-k) + " 0 " + (-s) + "Z";
  }}
  window.ctx = {{
    root: document.getElementById("root"),
    w: INIT.w, h: INIT.h, avoid: null, seed: INIT.seed,
    rng: rng, starPath: starPath,
    reducedMotion: !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches),
    onCleanup: function () {{}},
    pointer: null,
    onPointer: function (f) {{
      if (typeof f !== "function") return function () {{}};
      P.push(f);
      return function () {{ var k = P.indexOf(f); if (k >= 0) P.splice(k, 1); }};
    }},
  }};
  var ctx = window.ctx;
  // Hover only, like the app's frames: x, y, inside relative to #root.
  var P=[];function tell(x,y,i){{var p={{x:x,y:y,inside:i}};ctx.pointer={{x:x,y:y,inside:i}};for(var k=0;k<P.length;k++){{try{{P[k](p);}}catch(_){{}}}}}}window.addEventListener("pointermove",function(e){{var r=ctx.root.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top,i=x>=0&&y>=0&&x<r.width&&y<r.height;if(i||(ctx.pointer&&ctx.pointer.inside))tell(x,y,i);}},{{passive:true}});
  {safe_js}
}})();
</script>
</body>
</html>"""


def _script_json(value: Any) -> str:
    """JSON for inside a <script>: no "<" that could close it (a seed of
    "</script>" from the query string)."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _escape_close(s: str, tag: str) -> str:
    return re.sub(rf"</{tag}", rf"<\/{tag}", s or "", flags=re.IGNORECASE)


def render_preview_html(effect: dict[str, Any], w: int = 820, h: int = 172, seed: str = "Sample Creator") -> str:
    """Self-contained HTML preview of a custom effect on a mock creator banner."""
    w = max(280, min(int(w), 1400))
    h = max(120, min(int(h), 500))
    avoid = {"x1": 0, "x2": min(w, 340), "y1": 0, "y2": min(h, 130)}
    seed = str(seed)[:80]
    init_json = _script_json({"w": w, "h": h, "avoid": avoid, "seed": seed})
    safe_css = _escape_close(effect.get("css", ""), "style")
    safe_js = _escape_close(effect.get("js", ""), "script")
    user_html = effect.get("html", "")
    title = _html.escape(effect.get("name", "Profile Effect Preview"))
    initial = _html.escape((seed[:1] or "C").upper())
    handle = _html.escape(seed.lower().replace(" ", "_"))
    seed_text = _html.escape(seed)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{title} — Preview</title>
<style>
  :root {{
    --bg: #0c0e14; --surface: #131620; --surface-2: #1a1e2b;
    --border: #252b3b; --edge: #32394e;
    --text: #eef1f7; --text-dim: #b4bcd0; --muted: #7c859e;
    --accent: #7c6cf6; --accent-hover: #9082ff; --accent-bright: #aba0ff;
    --accent-text: #b7adff; --accent-rgb: 124, 108, 246;
    --glow: #9f93ff; --glow-rgb: 159, 147, 255;
    --on-accent: #ffffff; --on-glow: #0c0e14;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 28px; min-height: 100vh;
    background: #080a0f; color: var(--text);
    font-family: system-ui, -apple-system, sans-serif;
    display: flex; align-items: flex-start; justify-content: center;
  }}
  .banner {{
    position: relative; width: {w}px; height: {h}px;
    border-radius: 12px; border: 1px solid var(--border); overflow: hidden;
    background: radial-gradient(120% 100% at 0% 0%, rgba(var(--accent-rgb), 0.10), transparent 55%), var(--bg);
    padding: 18px 20px; display: flex; align-items: center; gap: 18px;
  }}
  .avatar {{
    position: relative; z-index: 2; width: 96px; height: 96px; border-radius: 50%; flex: none;
    background: linear-gradient(135deg, rgba(var(--glow-rgb), 0.35), rgba(var(--accent-rgb), 0.18));
    border: 1px solid rgba(var(--glow-rgb), 0.35);
    display: grid; place-items: center; font-size: 32px; font-weight: 700; color: var(--text);
  }}
  .meta {{ position: relative; z-index: 2; text-shadow: 0 0 4px var(--bg), 0 0 10px var(--bg); }}
  .name {{ font-size: 20px; font-weight: 700; margin: 0 0 4px; }}
  .handle {{ font-size: 13.5px; color: var(--accent-hover); font-family: ui-monospace, monospace; }}
  .sub {{ font-size: 12.5px; color: var(--muted); margin-top: 8px; }}
  #root {{ position: absolute; inset: 0; z-index: 1; pointer-events: none; overflow: hidden; }}
</style>
<style>{safe_css}</style>
</head>
<body>
  <div class="banner">
    <div id="root">{user_html}</div>
    <div class="avatar">{initial}</div>
    <div class="meta">
      <div class="name">{seed_text}</div>
      <div class="handle">@{handle}</div>
      <div class="sub">142 posts &middot; 3 accounts</div>
    </div>
  </div>
<script>
(function () {{
  var INIT = {init_json};
  function rng(str) {{
    var s = 1, src = str == null ? INIT.seed : String(str);
    for (var i = 0; i < src.length; i++) s = (s * 31 + src.charCodeAt(i)) % 2147483647 || 1;
    return function () {{ return (s = (s * 16807) % 2147483647) / 2147483647; }};
  }}
  function starPath(s) {{
    var k = s * 0.12;
    return "M0 " + (-s) + "C" + k + " " + (-k) + " " + k + " " + (-k) + " " + s + " 0C" + k + " " + k + " " + k + " " + k + " 0 " + s + "C" + (-k) + " " + k + " " + (-k) + " " + k + " " + (-s) + " 0C" + (-k) + " " + (-k) + " " + (-k) + " " + (-k) + " 0 " + (-s) + "Z";
  }}
  window.ctx = {{
    root: document.getElementById("root"),
    w: INIT.w, h: INIT.h, avoid: INIT.avoid, seed: INIT.seed,
    rng: rng, starPath: starPath,
    reducedMotion: !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches),
    onCleanup: function () {{}},
    pointer: null,
    onPointer: function (f) {{
      if (typeof f !== "function") return function () {{}};
      P.push(f);
      return function () {{ var k = P.indexOf(f); if (k >= 0) P.splice(k, 1); }};
    }},
  }};
  var ctx = window.ctx;
  // Hover only, like the app's frames: x, y, inside relative to #root.
  var P=[];function tell(x,y,i){{var p={{x:x,y:y,inside:i}};ctx.pointer={{x:x,y:y,inside:i}};for(var k=0;k<P.length;k++){{try{{P[k](p);}}catch(_){{}}}}}}window.addEventListener("pointermove",function(e){{var r=ctx.root.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top,i=x>=0&&y>=0&&x<r.width&&y<r.height;if(i||(ctx.pointer&&ctx.pointer.inside))tell(x,y,i);}},{{passive:true}});
  {safe_js}
}})();
</script>
</body>
</html>"""


def agent_manifest(base_url: str) -> dict[str, Any]:
    """Self-describing JSON guide so any AI agent can inspect, create, preview,
    and activate profile effects and app backgrounds via plain HTTP."""
    base = base_url.rstrip("/")
    state = load()
    return {
        "app": "FeedVlt",
        "summary": (
            "Create, tweak, preview, and activate custom creator banner overlays (profile effects) "
            "and full-screen app backgrounds using plain HTML, CSS, and JS."
        ),
        "endpoints": {
            "get_state": {"method": "GET", "url": f"{base}/api/profile-effects"},
            "update_prefs": {
                "method": "PUT",
                "url": f"{base}/api/profile-effects",
                "body": {
                    "enabled": "bool (optional)",
                    "fallback": "string effect id or 'none' (optional)",
                    "artist": "string person id (optional, pairs with 'effect')",
                    "effect": "string effect id, 'none', or null to reset (optional)",
                    "background": "string background id or 'none' (optional)",
                },
            },
            "save_profile_effect": {
                "method": "POST",
                "url": f"{base}/api/profile-effects/custom",
                "body": {"id": "optional (omit to create)", "name": "string", "hint": "string", "html": "string", "css": "string", "js": "string"},
            },
            "delete_profile_effect": {"method": "DELETE", "url": f"{base}/api/profile-effects/custom/<id>"},
            "preview_profile_effect": {
                "method": "GET",
                "url": f"{base}/api/profile-effects/preview/<id>?w=820&h=172&seed=Creator",
                "note": "Returns standalone HTML rendering the effect on a mock creator banner.",
            },
            "save_background": {
                "method": "POST",
                "url": f"{base}/api/profile-effects/backgrounds",
                "body": {"id": "optional (omit to create)", "name": "string", "hint": "string", "html": "string", "css": "string", "js": "string", "activate": "bool (optional, switches live background immediately)"},
            },
            "delete_background": {"method": "DELETE", "url": f"{base}/api/profile-effects/backgrounds/<id>"},
            "preview_background": {
                "method": "GET",
                "url": f"{base}/api/profile-effects/backgrounds/preview/<id>?w=960&h=540",
                "note": "Returns standalone HTML rendering the background behind a mock app shell.",
            },
        },
        "runtime": {
            "sandbox": "Transparent sandboxed iframe (pointer-events: none) over the banner or behind the app.",
            "css_vars": [
                "--accent", "--accent-hover", "--accent-rgb", "--glow", "--glow-rgb",
                "--bg", "--surface", "--surface-2", "--border", "--text", "--muted",
            ],
            "js_ctx": {
                "root": "HTMLElement filling the overlay",
                "w": "number width in px",
                "h": "number height in px",
                "avoid": "{ x1, x2, y1, y2 } safe zone over avatar & name (null for full-app backgrounds)",
                "seed": "string creator name",
                "rng": "(seed?) => () => 0..1 deterministic PRNG",
                "starPath": "(size) => string 4-point sparkle SVG path",
                "reducedMotion": "boolean prefers-reduced-motion",
                "onCleanup": "(fn) => void register teardown callback",
                "pointer": "{ x, y, inside } | null last cursor position in frame px (hover only, no clicks)",
                "onPointer": "(fn) => unsubscribe; fn({ x, y, inside }) while the cursor is over the frame, once with inside:false when it leaves",
            },
        },
        "builtins": {
            "profile_effects": ["celestial", "aurora", "stardust"],
            "backgrounds": ["cyber-rain", "grid-pulse", "ambient-orbs", "starfield", "none"],
        },
        "state": {
            "enabled": state["enabled"],
            "default_effect": state["fallback"],
            "active_background": state["background"],
            "artists": state["artists"],
            "custom_effects": [
                {
                    "id": e["id"], "name": e["name"], "hint": e["hint"],
                    "preview_url": f"{base}/api/profile-effects/preview/{e['id']}",
                }
                for e in state["custom"]
            ],
            "custom_backgrounds": [
                {
                    "id": b["id"], "name": b["name"], "hint": b["hint"],
                    "preview_url": f"{base}/api/profile-effects/backgrounds/preview/{b['id']}",
                }
                for b in state["custom_backgrounds"]
            ],
        },
    }
