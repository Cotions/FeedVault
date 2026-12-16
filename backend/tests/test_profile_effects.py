"""Profile effect and background previews (GET /api/profile-effects/.../preview):
they run an effect's own JS, so never at FeedVlt's origin."""
from conftest import H

EVIL = '</script><img src=x onerror="alert(1)">'


def _sandboxed(r):
    assert r.status_code == 200
    csp = r.headers["Content-Security-Policy"]
    policy = [p.strip() for p in csp.split(";")]
    assert "sandbox allow-scripts" in policy        # an opaque origin: no allow-same-origin
    assert "allow-same-origin" not in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_effect_preview_is_sandboxed_and_escapes_the_seed_and_name(client):
    r = client.post("/api/profile-effects/custom", headers=H,
                    json={"id": "fx1", "name": EVIL[:40], "html": "<b>fx</b>", "css": "", "js": "ctx.root;"})
    assert r.status_code == 200, r.get_json()
    r = client.get("/api/profile-effects/preview/fx1", headers=H, query_string={"seed": EVIL})
    _sandboxed(r)
    page = r.get_data(as_text=True)
    assert "<img src=x" not in page                    # neither the seed nor the name is markup
    assert page.count("</script>") == 1               # only the page's own script closes
    assert "<b>fx</b>" in page                        # the effect's own HTML is kept (sandboxed)


def test_background_preview_is_sandboxed_and_escapes_the_name(client):
    r = client.post("/api/profile-effects/backgrounds", headers=H,
                    json={"id": "bg1", "name": EVIL[:40], "html": "", "css": "", "js": ""})
    assert r.status_code == 200, r.get_json()
    r = client.get("/api/profile-effects/backgrounds/preview/bg1", headers=H)
    _sandboxed(r)
    page = r.get_data(as_text=True)
    assert "<img src=x" not in page
    assert page.count("</script>") == 1


def test_previews_need_the_header_like_every_api_route(client):
    client.post("/api/profile-effects/custom", headers=H, json={"id": "fx2", "js": ""})
    assert client.get("/api/profile-effects/preview/fx2").status_code == 403
    r = client.get("/api/profile-effects/preview/fx2",
                   headers={**H, "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_custom_styles_are_stored_in_shared_vlt_styles_folder(client):
    import json
    import os
    import profile_effects

    r = client.post("/api/profile-effects/custom", headers=H,
                    json={"id": "shared-fx", "name": "Shared FX", "html": "<i></i>", "css": "", "js": ""})
    assert r.status_code == 200, r.get_json()
    shared_path = os.path.join(profile_effects.shared_styles_dir(), "custom_styles.json")
    assert os.path.isfile(shared_path)
    with open(shared_path, "r", encoding="utf-8") as f:
        shared = json.load(f)
    assert any(e["id"] == "shared-fx" for e in shared["custom"])
