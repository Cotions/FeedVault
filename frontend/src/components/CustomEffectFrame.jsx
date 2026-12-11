import { useEffect, useMemo, useRef, useState } from "react";

// Theme CSS custom properties copied from the host document into the sandboxed
// effect iframe so user CSS & JS always match the active theme.
const THEME_VARS = [
  "--bg", "--surface", "--surface-2", "--border", "--edge",
  "--text", "--text-dim", "--muted",
  "--accent", "--accent-hover", "--accent-bright", "--accent-text", "--accent-rgb",
  "--glow", "--glow-rgb", "--on-accent", "--on-glow",
];

function readHostThemeVars() {
  const cs = getComputedStyle(document.documentElement);
  return THEME_VARS
    .map(name => {
      const val = cs.getPropertyValue(name).trim();
      return val ? `${name}: ${val};` : "";
    })
    .filter(Boolean)
    .join(" ");
}

function escapeCloseTag(str, tag) {
  return String(str || "").replace(new RegExp(`</${tag}`, "gi"), `<\\/${tag}`);
}

function buildSrcDoc({ html, css, js, w, h, avoid, seed, themeCss, token }) {
  const safeCss = escapeCloseTag(css, "style");
  const safeJs = escapeCloseTag(js, "script");
  const initPayload = JSON.stringify({ w, h, avoid: avoid || null, seed: String(seed || ""), token });

  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  :root { ${themeCss} }
  *, *::before, *::after { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    overflow: hidden; background: transparent; pointer-events: none;
  }
  #root { position: relative; width: 100%; height: 100%; overflow: hidden; }
</style>
<style id="user-css">${safeCss}</style>
</head>
<body>
<div id="root">${html || ""}</div>
<script>
(function () {
  var INIT = ${initPayload};
  var cleanups = [];
  function reportError(err) {
    try {
      var msg = err && err.message ? err.message : String(err);
      window.parent.postMessage({ type: "pfx-error", token: INIT.token, message: msg }, "*");
    } catch (_) {}
  }
  window.addEventListener("error", function (e) { reportError(e.error || e.message); });
  window.addEventListener("unhandledrejection", function (e) { reportError(e.reason); });

  function rng(str) {
    var s = 1;
    var src = str == null ? INIT.seed : String(str);
    for (var i = 0; i < src.length; i++) s = (s * 31 + src.charCodeAt(i)) % 2147483647 || 1;
    return function () { return (s = (s * 16807) % 2147483647) / 2147483647; };
  }
  function starPath(s) {
    var k = s * 0.12;
    return "M0 " + (-s) + "C" + k + " " + (-k) + " " + k + " " + (-k) + " " + s + " 0C" + k + " " + k + " " + k + " " + k + " 0 " + s + "C" + (-k) + " " + k + " " + (-k) + " " + k + " " + (-s) + " 0C" + (-k) + " " + (-k) + " " + (-k) + " " + (-k) + " 0 " + (-s) + "Z";
  }

  var ctx = {
    root: document.getElementById("root"),
    w: INIT.w,
    h: INIT.h,
    avoid: INIT.avoid,
    seed: INIT.seed,
    rng: rng,
    starPath: starPath,
    reducedMotion: !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches),
    onCleanup: function (fn) { if (typeof fn === "function") cleanups.push(fn); },
  };
  window.ctx = ctx;

  window.addEventListener("beforeunload", function () {
    for (var i = 0; i < cleanups.length; i++) {
      try { cleanups[i](); } catch (_) {}
    }
  });

  try {
    ${safeJs}
  } catch (err) {
    reportError(err);
  }
})();
</script>
</body>
</html>`;
}

// Sandboxed transparent iframe that runs any HTML/CSS/JS profile effect.
export default function CustomEffectFrame({ effect, seed, w, h, avoid, onError }) {
  const tokenRef = useRef(`pfx-${Math.random().toString(36).slice(2)}`);
  const [themeCss, setThemeCss] = useState(readHostThemeVars);

  // Stay in sync when the user switches or previews a theme.
  useEffect(() => {
    const sync = () => setThemeCss(readHostThemeVars());
    const mo = new MutationObserver(sync);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["style", "class"] });
    return () => mo.disconnect();
  }, []);

  useEffect(() => {
    if (!onError) return;
    const onMsg = e => {
      if (e.data?.type === "pfx-error" && e.data?.token === tokenRef.current) {
        onError(e.data.message);
      }
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, [onError]);

  const srcDoc = useMemo(() => {
    if (!effect || !w || !h) return "";
    return buildSrcDoc({
      html: effect.html,
      css: effect.css,
      js: effect.js,
      w,
      h,
      avoid,
      seed,
      themeCss,
      token: tokenRef.current,
    });
  }, [effect, seed, w, h, avoid, themeCss]);

  if (!srcDoc) return null;
  return (
    <iframe
      className="pfx-frame"
      title=""
      aria-hidden="true"
      tabIndex={-1}
      sandbox="allow-scripts"
      srcDoc={srcDoc}
    />
  );
}
