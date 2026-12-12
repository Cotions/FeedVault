import { useEffect, useRef, useState } from "react";
import { getEffectById, useEffectPrefs } from "../lib/profileEffects";
import CustomEffectFrame from "./CustomEffectFrame";

// Decorative overlay on the creator profile banner. Measures the host panel
// and the avatar/identity region (safe zone) and passes them to the effect.
export default function ProfileEffect({ effect, seed, avoidSelector = ".person-banner-pic, .person-banner-id" }) {
  const prefs = useEffectPrefs();
  const ref = useRef(null);
  const [size, setSize] = useState(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const width = el.clientWidth;
      const height = el.clientHeight;
      if (!width || !height) return;
      const box = el.getBoundingClientRect();
      const parent = el.parentElement;
      const targets = parent ? [...parent.querySelectorAll(avoidSelector)] : [];
      let avoid = null;
      if (targets.length) {
        let x1 = Infinity, y1 = Infinity, x2 = 0, y2 = 0;
        for (const t of targets) {
          const r = t.getBoundingClientRect();
          if (!r.width && !r.height) continue;
          x1 = Math.min(x1, Math.max(0, Math.round(r.left - box.left - 8)));
          y1 = Math.min(y1, Math.max(0, Math.round(r.top - box.top - 8)));
          x2 = Math.max(x2, Math.round(r.right - box.left + 16));
          y2 = Math.max(y2, Math.round(r.bottom - box.top + 12));
        }
        if (x2 > 0) avoid = { x1: Math.min(x1, 0), x2: Math.min(width, x2), y1: Math.max(0, y1), y2: Math.min(height, y2) };
      }
      setSize(s => (
        s
        && Math.abs(s.w - width) < 32
        && Math.abs(s.h - height) < 32
        && s.avoid?.x2 === avoid?.x2
          ? s
          : { w: width, h: height, avoid }
      ));
    };

    const ro = new ResizeObserver(measure);
    ro.observe(el);
    const parent = el.parentElement;
    if (parent) {
      for (const t of parent.querySelectorAll(avoidSelector)) ro.observe(t);
    }
    measure();
    return () => ro.disconnect();
  }, [avoidSelector]);

  const item = typeof effect === "object" ? effect : getEffectById(effect, prefs);

  return (
    <div className="pfx" ref={ref} aria-hidden="true">
      {item && size && (
        <CustomEffectFrame
          key={`${item.id}:${item.html?.length}:${item.css?.length}:${item.js?.length}`}
          effect={item}
          seed={seed}
          w={size.w}
          h={size.h}
          avoid={size.avoid}
        />
      )}
    </div>
  );
}
