// Unit tests for lib/vltPack.js: validation, manifest parsing, export
// round-tripping, and ID collision handling.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  BANK_SCHEMA, PACK_SCHEMA, MAX_CODE_LEN,
  validatePack, validateManifest,
  exportEffectPack, exportThemePack, exportBundlePack,
  resolveUniqueId, slugifyId,
} from "../src/lib/vltPack.js";

test("validates and round-trips profile-effect and background packs", () => {
  const fx = exportEffectPack(
    { id: "neon-sakura", name: "Neon Sakura", hint: "Drifting petals", html: "<div></div>", css: ".a{}", js: "" },
    "profile-effect",
    { author: "cotions", tags: ["Petals", "calm", "petals"] },
  );
  const res = validatePack(fx);
  assert.equal(res.ok, true);
  assert.equal(res.pack.schema, PACK_SCHEMA);
  assert.equal(res.pack.kind, "profile-effect");
  assert.deepEqual(res.pack.tags, ["petals", "calm"]);

  const bg = exportEffectPack(
    { id: "star-grid", name: "Star Grid", hint: "", html: "", css: "body{}", js: "" },
    "background",
  );
  const bgRes = validatePack(bg);
  assert.equal(bgRes.ok, true);
  assert.equal(bgRes.pack.kind, "background");
});

test("validates and round-trips theme packs and remaps preset IDs on export", () => {
  const presetExport = exportThemePack({ id: "phosphor", name: "Phosphor", base: "#4ADE80", glow: "#22D3EE" });
  assert.equal(presetExport.id, "phosphor-custom");
  const res = validatePack(presetExport);
  assert.equal(res.ok, true);
  assert.equal(res.pack.payload.base, "#4ade80");
  assert.equal(res.pack.payload.glow, "#22d3ee");
});

test("validates and round-trips bundle packs", () => {
  const bundle = exportBundlePack({
    name: "Cyber Sakura",
    hint: "Matching rose theme and petals",
    theme: { id: "sakura-theme", name: "Sakura", base: "#f472b6" },
    background: { id: "sakura-bg", name: "Sakura Night", html: "", css: "body{background:#090b10}", js: "" },
    profileEffect: { id: "sakura-fx", name: "Sakura Petals", html: "<i></i>", css: "", js: "" },
  }, { author: "cotions" });

  const res = validatePack(bundle);
  assert.equal(res.ok, true);
  assert.equal(res.pack.kind, "bundle");
  assert.equal(res.pack.payload.theme.id, "sakura-theme");
  assert.equal(res.pack.payload.background.id, "sakura-bg");
  assert.equal(res.pack.payload.profileEffect.id, "sakura-fx");
});

test("rejects malformed packs, oversized code, empty payloads, and bad hex", () => {
  assert.equal(validatePack(null).ok, false);
  assert.equal(validatePack({ schema: "wrong/v1", id: "a", kind: "theme", name: "A", payload: { base: "#112233" } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "../evil", kind: "theme", name: "A", payload: { base: "#112233" } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "a", kind: "profile-effect", name: "A", payload: { html: "  ", css: "", js: "" } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "a", kind: "profile-effect", name: "A", payload: { html: "x".repeat(MAX_CODE_LEN + 1) } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "a", kind: "theme", name: "A", payload: { base: "red" } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "a", kind: "theme", name: "A", payload: { base: "#112233", glow: "url(x)" } }).ok, false);
  assert.equal(validatePack({ schema: PACK_SCHEMA, id: "a", kind: "bundle", name: "A", payload: {} }).ok, false);
});

test("validateManifest resolves relative URLs and filters unsafe protocols", () => {
  const manifest = {
    schema: BANK_SCHEMA,
    name: "Cotions Style Bank",
    description: "Community packs",
    packs: [
      { id: "neon-sakura", kind: "profile-effect", name: "Neon Sakura", url: "packs/neon-sakura.json", tags: ["pink"] },
      { id: "evil-pack", kind: "profile-effect", name: "Evil", url: "javascript:alert(1)" },
      { id: "inline-theme", kind: "theme", name: "Inline Rose", pack: {
        schema: PACK_SCHEMA, id: "inline-theme", kind: "theme", name: "Inline Rose", payload: { base: "#f472b6" },
      } },
    ],
  };

  const res = validateManifest(manifest, "https://raw.githubusercontent.com/Cotions/vlt-styles/main/manifest.json");
  assert.equal(res.ok, true);
  assert.equal(res.manifest.packs.length, 2);
  assert.equal(
    res.manifest.packs[0].url,
    "https://raw.githubusercontent.com/Cotions/vlt-styles/main/packs/neon-sakura.json",
  );
  assert.equal(res.manifest.packs[1].id, "inline-theme");
  assert.ok(res.manifest.packs[1].pack);
});

test("resolveUniqueId and slugifyId keep IDs valid and collision-free", () => {
  assert.equal(slugifyId("Neon Sakura (v2)!"), "neon-sakura-v2");
  assert.equal(resolveUniqueId("sakura", ["other"]), "sakura");
  assert.equal(resolveUniqueId("sakura", ["sakura", "sakura-2"]), "sakura-3");
  const longId = "a".repeat(64);
  const bumped = resolveUniqueId(longId, [longId]);
  assert.ok(bumped.length <= 64);
  assert.ok(bumped.endsWith("-2"));
});
