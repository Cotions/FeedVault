import { useEffect, useRef } from "react";

/* The Feed's grid from the keyboard (#293), in Review's keys: J / L the
   previous / next card in the list's order, the arrows the card in that
   direction on screen (the grid is CSS columns: the next card in the list
   is under, not beside), Enter opens the focused card (its link), and in
   Select mode X ticks it (Space does already, PostCard.jsx). ↑ / ↓ scroll
   the page as ever until a card has focus. */

const CARDS = ".masonry > .post-card";
const LINK = "a.post-cover, a.post-textbody";

function center(el) {
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, left: r.left, right: r.right };
}

// The card from ``from`` in a direction: up / down in its column, or the
// nearest column left / right, the card there closest in height.
function toward(cards, from, key) {
  const a = center(from);
  let best = null, bestScore = Infinity;
  const horizontal = key === "ArrowLeft" || key === "ArrowRight";
  for (const c of cards) {
    if (c === from) continue;
    const b = center(c);
    let score;
    if (horizontal) {
      const dx = key === "ArrowLeft" ? a.x - b.x : b.x - a.x;
      if (dx < 20) continue;
      score = Math.round(dx / 20) * 1e5 + Math.abs(b.y - a.y);
    } else {
      if (b.right < a.left + 10 || b.left > a.right - 10) continue;   // another column
      const dy = key === "ArrowUp" ? a.y - b.y : b.y - a.y;
      if (dy <= 0) continue;
      score = dy;
    }
    if (score < bestScore) { bestScore = score; best = c; }
  }
  return best;
}

export function useCardKeys({ selectMode, onToggle }) {
  const opts = useRef({ selectMode, onToggle });
  useEffect(() => { opts.current = { selectMode, onToggle }; });
  useEffect(() => {
    function onKey(e) {
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
      const t = e.target;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable) return;
      if (document.querySelector("dialog[open], [role=alertdialog], [role=dialog], [role=menu]")) return;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      if (!["j", "l", "x", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(key)) return;
      const cards = [...document.querySelectorAll(CARDS)];
      if (!cards.length) return;
      const card = document.activeElement?.closest?.(CARDS) || null;
      if (key === "x") {
        if (!card || !opts.current.selectMode) return;
        e.preventDefault();
        if (!e.repeat) opts.current.onToggle?.(cards.indexOf(card), e.shiftKey);
        return;
      }
      // Up and down scroll the page until a card has focus.
      if (!card && (key === "ArrowUp" || key === "ArrowDown")) return;
      let to;
      if (!card) to = cards[0];
      else if (key === "j") to = cards[cards.indexOf(card) - 1];
      else if (key === "l") to = cards[cards.indexOf(card) + 1];
      else to = toward(cards, card, key);
      e.preventDefault();
      to?.querySelector(LINK)?.focus();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
