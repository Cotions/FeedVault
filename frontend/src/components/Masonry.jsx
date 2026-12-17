import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { columnCount, columnWidth, place, positions, visibleKeys } from "../lib/masonry";

/* The Feed's grid: a stable, windowed masonry (lib/masonry.js places the items).
   Items stay in the DOM in list order, each absolutely positioned in its
   column, so Tab, screen readers and selection ranges follow the feed's
   order while the eye reads columns. Past WINDOW_FROM items, only cards near
   the viewport (plus the focused card, so keyboard focus never drops to
   <body>) stay mounted in the DOM — freeing off-screen <img> bitmaps and
   <Video> decoders as the user scrolls deep into a feed. */
const WINDOW_FROM = 80;
const OVERSCAN = 1000;
const BAND_STEP = 200;

function readNumber(style, name, fallback) {
  const v = parseFloat(style.getPropertyValue(name));
  return Number.isFinite(v) ? v : fallback;
}

export default function Masonry({ items, getKey, estimate, renderItem, className = "", style, ...rest }) {
  const box = useRef(null);
  const [geom, setGeom] = useState({ width: 0, min: 250, gap: 16 });
  const [heights, setHeights] = useState(() => new Map());
  const [placement, setPlacement] = useState(null);
  const [band, setBand] = useState(() => ({ top: -OVERSCAN, bottom: 1200 + OVERSCAN }));
  const [focusedKey, setFocusedKey] = useState(null);
  const observer = useRef(null);
  const observed = useRef(new Set());
  const windowing = items.length >= WINDOW_FROM;

  // The container's width and the CSS sizes, before the first paint and on
  // every resize (a narrow window changes --masonry-col and --masonry-gap).
  useLayoutEffect(() => {
    const el = box.current;
    const read = () => {
      const cs = getComputedStyle(el);
      const next = { width: el.clientWidth, min: readNumber(cs, "--masonry-col", 250), gap: readNumber(cs, "--masonry-gap", 16) };
      setGeom(g => (g.width === next.width && g.min === next.min && g.gap === next.gap ? g : next));
    };
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Track the viewport band in container coordinates when windowing is active.
  // Quantized by BAND_STEP so scrolling stays smooth without per-pixel re-renders.
  useEffect(() => {
    if (!windowing) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const el = box.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const rawTop = -rect.top - OVERSCAN;
      const rawBottom = -rect.top + window.innerHeight + OVERSCAN;
      const top = Math.floor(rawTop / BAND_STEP) * BAND_STEP;
      const bottom = Math.ceil(rawBottom / BAND_STEP) * BAND_STEP;
      setBand(prev => (prev.top === top && prev.bottom === bottom ? prev : { top, bottom }));
    };
    const onScroll = () => { if (!raf) raf = requestAnimationFrame(update); };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [windowing]);

  // One observer for every item: a card whose height changes (an image of
  // unknown size loading, a resize) moves the cards under it in its column.
  useLayoutEffect(() => {
    const ro = new ResizeObserver(entries => {
      setHeights(prev => {
        let next = null;
        for (const e of entries) {
          const key = e.target.dataset.masonryKey;
          const h = e.target.offsetHeight;
          if (key == null || !e.target.isConnected || prev.get(key) === h) continue;
          next ??= new Map(prev);
          next.set(key, h);
        }
        return next || prev;
      });
    });
    observer.current = ro;
    return () => { ro.disconnect(); observer.current = null; observed.current = new Set(); };
  }, []);

  const { width, min, gap } = geom;
  const cols = columnCount(width, min, gap);
  const colW = columnWidth(width, cols, gap);
  const keys = items.map(item => String(getKey(item)));
  const indexByKey = new Map(keys.map((k, i) => [k, i]));
  const byKey = new Map(items.map((item, i) => [keys[i], item]));
  const heightOf = k => heights.get(k) ?? estimate(byKey.get(k), colW);
  // Placed again only when the list or the column count changed (React's
  // "state from the previous render"): an appended page keeps every column.
  let placed = placement;
  if (!placed || placed.cols !== cols || placed.keys.length !== keys.length || placed.keys.some((k, i) => k !== keys[i])) {
    placed = place(placement, keys, cols, heightOf, gap);
    setPlacement(placed);
  }
  const { tops, height } = positions(placed, heightOf, gap);
  const pinned = focusedKey && indexByKey.has(focusedKey) ? new Set([focusedKey]) : null;
  const renderedKeys = windowing ? visibleKeys(keys, tops, heightOf, band.top, band.bottom, pinned) : keys;

  // New items: measured before the paint, so they show where they belong.
  useLayoutEffect(() => {
    if (!width || !renderedKeys.length) return;   // not laid out yet: the next render measures
    const el = box.current;
    // Cards windowed out of the DOM: stop observing them, so the observer
    // doesn't keep detached nodes (and their images) alive.
    for (const node of observed.current) {
      if (node.isConnected) continue;
      observer.current?.unobserve(node);
      observed.current.delete(node);
    }
    let next = null;
    for (const child of el.children) {
      const key = child.dataset.masonryKey;
      if (key == null) continue;
      if (!observed.current.has(child)) {
        observed.current.add(child);
        observer.current?.observe(child);
      }
      const h = child.offsetHeight;
      if (heights.get(key) !== h) {
        next ??= new Map(heights);
        next.set(key, h);
      }
    }
    // Forget heights of items that left the list, so the map can't grow forever.
    const base = next || heights;
    if (base.size > placed.keys.length + 60) {
      const keep = new Set(placed.keys);
      const pruned = new Map([...base].filter(([k]) => keep.has(k)));
      if (pruned.size !== base.size) next = pruned;
    }
    // Measuring the DOM before paint is what a layout effect is for.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (next) setHeights(next);
  }, [width, heights, placed, renderedKeys]);

  function onFocusCapture(e) {
    const k = e.target.closest?.(".masonry-item")?.dataset?.masonryKey ?? null;
    if (k !== focusedKey) setFocusedKey(k);
  }

  function onBlurCapture(e) {
    if (!e.currentTarget.contains(e.relatedTarget)) setFocusedKey(null);
  }

  return (
    <div
      ref={box}
      className={`masonry ${className}`.trim()}
      style={{ ...style, height }}
      onFocusCapture={onFocusCapture}
      onBlurCapture={onBlurCapture}
      {...rest}
    >
      {renderedKeys.map(key => {
        const i = indexByKey.get(key);
        return (
          <div
            key={key}
            className="masonry-item"
            data-masonry-key={key}
            style={{ width: colW, left: placed.col.get(key) * (colW + gap), top: tops.get(key) }}
          >
            {renderItem(items[i], i)}
          </div>
        );
      })}
    </div>
  );
}
