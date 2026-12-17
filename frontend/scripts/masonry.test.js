// Checks for lib/masonry.js: the Feed's stable masonry placement. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { columnCount, columnWidth, place, positions, visibleKeys, estimatePostHeight } from "../src/lib/masonry.js";

const H = { a: 100, b: 300, c: 120, d: 80, e: 200, f: 50, g: 90 };
const hOf = k => H[k];

test("column count and width follow CSS column-width", () => {
  assert.equal(columnCount(0, 250, 16), 1);
  assert.equal(columnCount(249, 250, 16), 1);
  assert.equal(columnCount(516, 250, 16), 2);
  assert.equal(columnCount(1100, 250, 16), 4);
  assert.equal(columnWidth(516, 2, 16), 250);
});

test("each item goes to the shortest column, in order", () => {
  const p = place(null, ["a", "b", "c", "d"], 2, hOf, 10);
  assert.deepEqual(["a", "b", "c", "d"].map(k => p.col.get(k)), [0, 1, 0, 0]);
  const { tops, height } = positions(p, hOf, 10);
  assert.deepEqual(["a", "b", "c", "d"].map(k => tops.get(k)), [0, 0, 110, 240]);
  assert.equal(height, 320);
});

test("appending keeps every placed item where it was", () => {
  const first = place(null, ["a", "b", "c", "d"], 2, hOf, 10);
  const before = positions(first, hOf, 10).tops;
  // Even with heights that would have balanced the columns differently.
  const grown = k => (k === "a" ? 900 : H[k]);
  const next = place(first, ["a", "b", "c", "d", "e", "f"], 2, grown, 10);
  for (const k of ["a", "b", "c", "d"]) assert.equal(next.col.get(k), first.col.get(k));
  assert.equal(next.col.get("e"), 1);                 // column 1 is the shorter now
  const after = positions(next, hOf, 10).tops;
  for (const k of ["a", "b", "c", "d"]) assert.equal(after.get(k), before.get(k));
});

test("a removed item leaves its column, the others keep theirs", () => {
  const first = place(null, ["a", "b", "c", "d"], 2, hOf, 10);
  const next = place(first, ["a", "c", "d", "g"], 2, hOf, 10);
  for (const k of ["a", "c", "d"]) assert.equal(next.col.get(k), first.col.get(k));
  assert.equal(next.col.get("g"), 1);
});

test("a new list or a new column count places everything again", () => {
  const first = place(null, ["a", "b", "c", "d"], 2, hOf, 10);
  const fresh = place(first, ["g", "a", "b", "c", "d"], 2, hOf, 10);
  assert.equal(fresh.col.get("g"), 0);
  assert.equal(fresh.col.get("a"), 1);
  const three = place(first, ["a", "b", "c", "d"], 3, hOf, 10);
  assert.deepEqual(["a", "b", "c", "d"].map(k => three.col.get(k)), [0, 1, 2, 0]);
});

test("placing the same list again changes nothing", () => {
  const first = place(null, ["a", "b", "c"], 3, hOf, 10);
  const again = place(first, ["a", "b", "c"], 3, () => 1, 10);
  assert.deepEqual([...again.col], [...first.col]);
});

test("estimates: the cover's ratio, clamped, and text-only posts", () => {
  const tall = estimatePostHeight({ cover: { width: 100, height: 1000 } }, 250);
  const wide = estimatePostHeight({ cover: { width: 1000, height: 100 } }, 250);
  const square = estimatePostHeight({ cover: { width: 500, height: 500 } }, 250);
  const unknown = estimatePostHeight({ cover: { width: null, height: null } }, 250);
  assert.equal(tall - wide, 560 - 90);
  assert.ok(unknown > square);
  const short = estimatePostHeight({ cover: null, text: "hi" }, 250);
  const long = estimatePostHeight({ cover: null, text: "word ".repeat(400) }, 250);
  assert.ok(long > short && long < 400);
});

test("visibleKeys keeps only items overlapping the band plus pinned keys, in feed order", () => {
  const keys = ["a", "b", "c", "d", "e"];
  const p = place(null, keys, 2, hOf, 10);
  const { tops } = positions(p, hOf, 10);
  // a:[0,100], b:[0,300], c:[110,230], d:[240,320], e:[310,510]
  assert.deepEqual(visibleKeys(keys, tops, hOf, 250, 350), ["b", "d", "e"]);
  assert.deepEqual(visibleKeys(keys, tops, hOf, 250, 350, new Set(["a"])), ["a", "b", "d", "e"]);
  assert.deepEqual(visibleKeys(keys, tops, hOf, 600, 900), []);
});
