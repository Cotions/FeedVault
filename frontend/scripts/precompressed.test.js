// The build writes brotli and gzip copies of its scripts and style sheets
// (vite.config.js's precompressed), which the backend sends as is to a
// browser that takes them (app.py's _send_asset): the same bytes once
// decoded, a quarter of them on the wire.
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import config, { compressed, precompressed } from "../vite.config.js";

test("the build has the precompressed plugin", () => {
  assert.ok(config.plugins.flat().some(p => p?.name === "feedvault-precompressed"));
});

test("each copy decodes to the file", () => {
  const data = Buffer.from("const feed = () => 'FeedVault';\n".repeat(500));
  const out = compressed(data);
  assert.deepEqual(zlib.brotliDecompressSync(out[".br"]), data);
  assert.deepEqual(zlib.gunzipSync(out[".gz"]), data);
  assert.ok(out[".br"].length < data.length / 10 && out[".gz"].length < data.length / 10);
});

test("only the assets' scripts and style sheets get copies, and only smaller ones", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "fv-precompressed-"));
  try {
    fs.mkdirSync(path.join(dir, "assets"));
    const files = {
      "index.html": "<p>dashboard</p>".repeat(200),
      "assets/index-AbCd1234.js": "export const a = 1;\n".repeat(400),
      "assets/index-EfGh5678.css": ".card { color: red }\n".repeat(400),
      "assets/font-IjKl9012.woff2": "wOF2",
      "assets/fonts-x.LICENSE.txt": "SIL OFL\n".repeat(200),
      "assets/tiny-MnOp3456.js": "1",
    };
    for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(dir, name), text);
    precompressed().writeBundle({ dir }, Object.fromEntries(Object.keys(files).map(n => [n, {}])));
    const made = fs.readdirSync(dir, { recursive: true }).filter(f => /\.(br|gz)$/.test(f)).sort();
    assert.deepEqual(made, [
      "assets/index-AbCd1234.js.br", "assets/index-AbCd1234.js.gz",
      "assets/index-EfGh5678.css.br", "assets/index-EfGh5678.css.gz",
    ]);
    const css = path.join(dir, "assets/index-EfGh5678.css");
    assert.deepEqual(zlib.brotliDecompressSync(fs.readFileSync(css + ".br")), fs.readFileSync(css));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
