// How CI splits the browser tests (.github/workflows/ci.yml, job e2e-shard):
// one job per shard, each on a runner of its own with its own throwaway
// instance (global-setup.js), so no two shards share a vault, a port or a
// browser. A shard is a set of Playwright projects, balanced by their CI
// times; every project is in exactly one (scripts/e2eShards.test.js checks
// it against playwright.config.js, so a new project fails npm test until it
// has a shard). npm run e2e, locally, still runs every project in one go.
//
//   node e2e/shards.js <n>   prints shard n's --project arguments
import { pathToFileURL } from "node:url";

// CI seconds per project (run of 2026-12-15): layout 136, desktop 111,
// states 93, phone 84, desktop-links 84, layout-zoom 73, desktop-more 76,
// desktop-people 74, desktop-edits 72, desktop-menus 31, themes 30. About
// 150 a shard.
export const SHARDS = [
  ["layout"],
  ["desktop", "themes"],
  ["desktop-links", "desktop-edits"],
  ["states", "desktop-menus"],
  ["phone", "desktop-people"],
  ["layout-zoom", "desktop-more"],
];

export function shardArgs(n) {
  const shard = /^\d+$/.test(String(n)) ? SHARDS[Number(n) - 1] : undefined;
  if (!shard) throw new Error(`e2e: no shard ${n} (1 to ${SHARDS.length})`);
  return shard.map(p => `--project=${p}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  console.log(shardArgs(process.argv[2]).join(" "));
}
