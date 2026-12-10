import { useEffect, useState } from "react";
import { getConfig } from "./api";

/* Every platform's presets, with their options (GET /api/config
   ``source_defaults``: Settings → Presets' blocks), shared by every preset
   picker on a page: a source's own row only names the presets it can
   follow, the picker shows what each downloads. Loaded once, again after
   refreshPresets() (a preset made, saved or deleted) or when a picker
   opens (``refresh``). Until it is in, the pickers show names only. */
let cache = null;            // { data } once loaded, { data: null } while loading
const subs = new Set();

function load() {
  const mine = { data: cache?.data ?? null };
  cache = mine;
  getConfig().then(
    c => {
      if (cache !== mine) return;
      mine.data = c?.source_defaults || [];
      for (const f of subs) f(mine.data);
    },
    () => { if (cache === mine && !mine.data) cache = null; },
  );
}

/* Load them again; the pickers on screen take the new ones. */
export function refreshPresets() {
  if (subs.size) load();
  else cache = null;
}

/* [block]: one per tool and platform, or null while loading. */
export function usePresetBlocks() {
  const [data, setData] = useState(() => cache?.data ?? null);
  useEffect(() => {
    subs.add(setData);
    if (!cache) load();
    return () => { subs.delete(setData); };
  }, []);
  return data;
}

/* The block of one tool and platform, or null. */
export const blockOf = (blocks, tool, platform) => (blocks || []).find(b => b.tool === tool && b.platform === platform) || null;
