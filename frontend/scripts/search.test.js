// Checks for lib/search.js: which pages the header's search box searches,
// and what the Creators page's search finds. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  FEED_SCOPE, accountMatches, linkMatches, scopeText, searchScope, sourceMatches,
} from "../src/lib/search.js";

test("the Feed, Creators and Links search themselves; any other page, a person's too, sends it to the Feed", () => {
  assert.equal(searchScope("/"), FEED_SCOPE);
  assert.equal(searchScope("/creators").placeholder, "Search creators, accounts, links…");
  assert.equal(searchScope("/links").label, "Search links");
  for (const path of ["/people/12", "/tags", "/review", "/settings", "/people/12/more", "/creators/x", "/p/instagram/abc"]) {
    assert.equal(searchScope(path), null, path);
  }
});

test("the box's words: all posts for a page that sends it to the Feed, a person's page included", () => {
  assert.equal(scopeText(null).placeholder, "Search all posts…");
  assert.equal(scopeText(null).short, "Search posts");
  assert.equal(scopeText(searchScope("/people/3")).placeholder, "Search all posts…");
  assert.equal(scopeText(searchScope("/creators")), searchScope("/creators"));
});

test("an account matches by any handle, name or id; a source by target or address; a link by address, title or notes", () => {
  assert.ok(accountMatches({ handle: "new.name", handles: [{ handle: "old.name" }], id: "123" }, "old"));
  assert.ok(accountMatches({ handle: "x", name: "Display Name", id: "123" }, "display"));
  assert.ok(sourceMatches({ target: "somebody", tool: "instaloader" }, "some"));
  assert.ok(sourceMatches({ target: "https://x.com/somebody", url: "https://x.com/somebody", tool: "gallery-dl" }, "x.com"));
  const l = { url: "https://www.patreon.com/ada", title: "Patreon", notes: "Monthly sketches" };
  assert.ok(linkMatches(l, "patreon"));
  assert.ok(linkMatches(l, "monthly ada"));
  assert.ok(!linkMatches(l, "discord"));
  // No title: the label it shows (lib/links.js linkLabel); a title hides it.
  assert.ok(linkMatches({ url: "https://ko-fi.com/ada", title: "", label: "Ko-fi tips", notes: "" }, "tips"));
  assert.ok(!linkMatches({ url: "https://ko-fi.com/ada", title: "Support", label: "Ko-fi tips", notes: "" }, "tips"));
});
