import { useLayoutEffect, useRef, useState } from "react";
import { columnCount, columnWidth, place, positions } from "../lib/masonry";

/* The Feed's grid: a stable masonry (lib/masonry.js places the items).
   Items stay in the DOM in list order, each absolutely positioned in its
   column, so Tab, screen readers and selection ranges follow the feed's
   order while the eye reads columns. The column width and gap come from
   CSS (--masonry-col, --masonry-gap on the container), the column count
   from the container's width (a ResizeObserver). Each item is measured
   (offsetHeight, so the cards' rise animation does not count) and its
   column stacks the measured heights; before that, ``estimate(item,
   width)`` stands in. Other props go to the container. */
function readNumber(style, name, fallback) {
  const v = parseFloat(style.getPropertyValue(name));
  return Number.isFinite(v) ? v : fallback;
}

export default function Masonry({ items, getKey, estimate, renderItem, className = "", style, ...rest }) {
  const box = useRef(null);
  const [geom, setGeom] = useState({ width: 0, min: 250, gap: 16 });
  const [heights, setHeights] = useState(() => new Map());
  const [placement, setPlacement] = useState(null);
  const observer = useRef(null);
  const observed = useRef(new WeakSet());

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
    return () => { ro.disconnect(); observer.current = null; observed.current = new WeakSet(); };
  }, []);

  const { width, min, gap } = geom;
  const cols = columnCount(width, min, gap);
  const colW = columnWidth(width, cols, gap);
  const keys = items.map(item => String(getKey(item)));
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

  // New items: measured before the paint, so they show where they belong.
  useLayoutEffect(() => {
    if (!width) return;                 // not laid out yet: the next render measures
    const el = box.current;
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
    if (next) setHeights(next);
  }, [width, heights, placed]);

  return (
    <div ref={box} className={`masonry ${className}`.trim()} style={{ ...style, height }} {...rest}>
      {items.map((item, i) => {
        const key = keys[i];
        return (
          <div
            key={key}
            className="masonry-item"
            data-masonry-key={key}
            style={{ width: colW, left: placed.col.get(key) * (colW + gap), top: tops.get(key) }}
          >
            {renderItem(item, i)}
          </div>
        );
      })}
    </div>
  );
}
