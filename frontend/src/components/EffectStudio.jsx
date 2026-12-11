import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Icon from "./Icon";
import CustomEffectFrame from "./CustomEffectFrame";
import {
  AI_PROMPT_TEMPLATE, BG_AI_PROMPT_TEMPLATE,
  BG_STARTER_TEMPLATES, STARTER_TEMPLATES,
} from "../lib/effectBuiltins";

const PROFILE_VIEWPORTS = [
  { id: "wide",    label: "Wide",    width: 820, height: 168 },
  { id: "medium",  label: "Medium",  width: 580, height: 172 },
  { id: "compact", label: "Compact", width: 340, height: 210 },
  { id: "all",     label: "All sizes" },
];

const BG_VIEWPORTS = [
  { id: "wide",    label: "Desktop", width: 820, height: 240 },
  { id: "medium",  label: "Tablet",  width: 560, height: 220 },
  { id: "compact", label: "Mobile",  width: 320, height: 220 },
  { id: "all",     label: "All sizes" },
];

const SEEDS = ["Nova Atelier", "Kuro Studio", "Sora Visuals", "Mina Works"];

const TABS = [
  { id: "html",  label: "HTML",  placeholder: "<!-- Optional HTML / SVG markup -->\n<div class=\"glow\"></div>" },
  { id: "css",   label: "CSS",   placeholder: "/* Styles & @keyframes (theme vars like var(--glow) work here) */" },
  { id: "js",    label: "JS",    placeholder: "// Optional script — ctx gives { root, w, h, avoid, seed, rng, starPath, reducedMotion, onCleanup }" },
  { id: "guide", label: "Guide" },
];

function PreviewBanner({ effect, seed, width, height, replayKey, showSafe, onError, label }) {
  const compact = width <= 380;
  const avoid = useMemo(
    () => (compact
      ? { x1: 0, x2: Math.min(width, 250), y1: 0, y2: 112 }
      : { x1: 0, x2: Math.min(width, 340), y1: 0, y2: 124 }),
    [width, compact],
  );

  return (
    <div className="pfx-stage-slot">
      {label && <div className="pfx-stage-label">{label} ({width}×{height})</div>}
      <div
        className={`pfx-mock-banner${compact ? " is-compact" : ""}`}
        style={{ width: "100%", maxWidth: `${width}px`, height: `${height}px` }}
      >
        <div className="pfx">
          <CustomEffectFrame
            key={`${replayKey}:${width}:${height}:${seed}`}
            effect={effect}
            seed={seed}
            w={width}
            h={height}
            avoid={avoid}
            onError={onError}
          />
        </div>
        {showSafe && (
          <div
            className="pfx-safe-zone"
            style={{
              left: `${avoid.x1}px`,
              top: `${avoid.y1}px`,
              width: `${avoid.x2 - avoid.x1}px`,
              height: `${avoid.y2 - avoid.y1}px`,
            }}
          >
            <span>avoid ({avoid.x2}×{avoid.y2})</span>
          </div>
        )}
        <div className="pfx-mock-avatar" aria-hidden="true">{seed.slice(0, 1).toUpperCase()}</div>
        <div className="pfx-mock-id">
          <div className="pfx-mock-name">{seed}</div>
          <div className="pfx-mock-handle">@{seed.toLowerCase().replace(/\s+/g, "_")}</div>
          <div className="pfx-mock-sub">142 posts &middot; 3 accounts</div>
        </div>
      </div>
    </div>
  );
}

function PreviewAppShell({ effect, width, height, replayKey, onError, label }) {
  const compact = width <= 380;
  return (
    <div className="pfx-stage-slot">
      {label && <div className="pfx-stage-label">{label} ({width}×{height})</div>}
      <div
        className={`pfx-mock-app${compact ? " is-compact" : ""}`}
        style={{ width: "100%", maxWidth: `${width}px`, height: `${height}px` }}
      >
        <div className="pfx">
          <CustomEffectFrame
            key={`${replayKey}:${width}:${height}`}
            effect={effect}
            seed="app-bg"
            w={width}
            h={height}
            avoid={null}
            onError={onError}
          />
        </div>
        <div className="pfx-mock-app-head">
          <span className="pfx-mock-dot" />
          <span className="pfx-mock-bar" style={{ width: 78 }} />
          <span className="pfx-mock-bar" style={{ width: 130, marginLeft: "auto" }} />
        </div>
        <div className="pfx-mock-app-body">
          {!compact && (
            <div className="pfx-mock-app-side">
              <span className="pfx-mock-nav is-on" />
              <span className="pfx-mock-nav" />
              <span className="pfx-mock-nav" />
              <span className="pfx-mock-nav" />
            </div>
          )}
          <div className="pfx-mock-app-grid">
            <span className="pfx-mock-tile" />
            <span className="pfx-mock-tile" />
            <span className="pfx-mock-tile" />
            {!compact && <span className="pfx-mock-tile" />}
            {!compact && <span className="pfx-mock-tile" />}
            {!compact && <span className="pfx-mock-tile" />}
          </div>
        </div>
      </div>
    </div>
  );
}

/* CodePen / IDE-style studio for creating and tweaking custom profile effects
   or full-app backgrounds with live visualisation across viewport sizes. */
export default function EffectStudio({ initial, onSave, onCancel, mode = "profile", agentPath = "/api/profile-effects/agent" }) {
  const isBg = mode === "background";
  const viewports = isBg ? BG_VIEWPORTS : PROFILE_VIEWPORTS;
  const templates = isBg ? BG_STARTER_TEMPLATES : STARTER_TEMPLATES;
  const aiPrompt = isBg ? BG_AI_PROMPT_TEMPLATE : AI_PROMPT_TEMPLATE;
  const [name, setName] = useState(initial.name || "");
  const [hint, setHint] = useState(initial.hint || "");
  const [html, setHtml] = useState(initial.html || "");
  const [css, setCss] = useState(initial.css || "");
  const [js, setJs] = useState(initial.js || "");
  const [tab, setTab] = useState(() => (initial.js ? "js" : initial.css ? "css" : "html"));
  const [viewport, setViewport] = useState("wide");
  const [seedIdx, setSeedIdx] = useState(0);
  const [showSafe, setShowSafe] = useState(false);
  const [replayKey, setReplayKey] = useState(0);
  const [error, setError] = useState(null);
  const [copiedPrompt, setCopiedPrompt] = useState(false);
  const [copiedAgent, setCopiedAgent] = useState(false);
  const [saving, setSaving] = useState(false);

  // Debounced live preview state so typing stays responsive.
  const [live, setLive] = useState(() => ({ id: initial.id || "draft", html, css, js }));
  useEffect(() => {
    const t = setTimeout(() => {
      setError(null);
      setLive({ id: initial.id || "draft", html, css, js });
    }, 280);
    return () => clearTimeout(t);
  }, [html, css, js, initial.id]);

  const handleSave = useCallback(async () => {
    if (saving) return;
    setSaving(true);
    try {
      await onSave({
        id: initial.id,
        name: name.trim() || "Untitled effect",
        hint: hint.trim(),
        html,
        css,
        js,
      });
    } finally {
      setSaving(false);
    }
  }, [saving, onSave, initial.id, name, hint, html, css, js]);

  useEffect(() => {
    const onKey = e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        handleSave();
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onCancel();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [handleSave, onCancel]);

  const codeValue = tab === "html" ? html : tab === "css" ? css : js;
  const setCodeValue = tab === "html" ? setHtml : tab === "css" ? setCss : setJs;
  const lineCount = codeValue ? codeValue.split("\n").length : 1;

  function onEditorKeyDown(e) {
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next = `${codeValue.slice(0, start)}  ${codeValue.slice(end)}`;
      setCodeValue(next);
      requestAnimationFrame(() => {
        el.selectionStart = el.selectionEnd = start + 2;
      });
    }
  }

  function applyTemplate(tplId) {
    const tpl = templates.find(t => t.id === tplId);
    if (!tpl) return;
    setHtml(tpl.html);
    setCss(tpl.css);
    setJs(tpl.js);
    if (!name.trim()) setName(tpl.id === "blank" ? (isBg ? "My background" : "My effect") : tpl.label);
    if (!hint.trim() && tpl.hint) setHint(tpl.hint);
    setError(null);
    setReplayKey(k => k + 1);
  }

  async function copyPrompt() {
    try {
      await navigator.clipboard.writeText(aiPrompt);
      setCopiedPrompt(true);
      setTimeout(() => setCopiedPrompt(false), 1800);
    } catch {
      /* clipboard blocked */
    }
  }

  async function copyAgentUrl() {
    try {
      const url = `${window.location.origin}${agentPath}`;
      await navigator.clipboard.writeText(url);
      setCopiedAgent(true);
      setTimeout(() => setCopiedAgent(false), 1800);
    } catch {
      /* clipboard blocked */
    }
  }

  const seed = SEEDS[seedIdx];
  const onPreviewError = useCallback(msg => setError(msg), []);
  const previewTargets = viewport === "all"
    ? viewports.filter(v => v.id !== "all")
    : [viewports.find(v => v.id === viewport) || viewports[0]];

  const tabFilled = { html: !!html.trim(), css: !!css.trim(), js: !!js.trim() };

  return (
    <div className="pfx-studio-overlay" onClick={e => e.target === e.currentTarget && onCancel()}>
      <div className="pfx-studio" role="dialog" aria-modal="true" aria-label={isBg ? "Background Studio" : "Profile Effect Studio"}>
        <div className="pfx-studio-head">
          <div className="pfx-studio-title">
            <Icon name="sparkle" size={16} />
            <span>{isBg ? "Background Studio" : "Effect Studio"}</span>
          </div>
          <div className="pfx-studio-meta">
            <input
              type="text"
              className="pfx-studio-name"
              value={name}
              onChange={e => setName(e.target.value)}
              placeholder={isBg ? "Background name" : "Effect name"}
              aria-label={isBg ? "Background name" : "Effect name"}
              maxLength={40}
            />
            <input
              type="text"
              className="pfx-studio-hint"
              value={hint}
              onChange={e => setHint(e.target.value)}
              placeholder="Short description (optional)"
              aria-label="Description"
              maxLength={120}
            />
          </div>
          <div className="pfx-studio-head-actions">
            <select
              className="sort-select pfx-studio-tpl"
              aria-label="Load starter template"
              value=""
              onChange={e => e.target.value && applyTemplate(e.target.value)}
            >
              <option value="">Load template…</option>
              {templates.map(t => (
                <option key={t.id} value={t.id}>{t.label}</option>
              ))}
            </select>
            <button type="button" className="btn-secondary" onClick={onCancel}>Cancel</button>
            <button type="button" className="btn-primary" disabled={saving} onClick={handleSave}>
              {saving ? "Saving…" : (isBg ? "Save background" : "Save effect")}
            </button>
          </div>
        </div>

        <div className="pfx-studio-preview">
          <div className="pfx-stage-bar">
            <div className="pfx-vp-group" role="group" aria-label="Preview size">
              {viewports.map(v => (
                <button
                  key={v.id}
                  type="button"
                  className={`pfx-vp-btn${viewport === v.id ? " is-on" : ""}`}
                  onClick={() => setViewport(v.id)}
                >
                  {v.label}
                </button>
              ))}
            </div>
            <div className="pfx-stage-controls">
              <button
                type="button"
                className="btn-ghost"
                onClick={() => { setError(null); setReplayKey(k => k + 1); }}
                title="Replay animation"
              >
                <Icon name="refresh" size={13} />Replay
              </button>
              {!isBg && (
                <>
                  <button
                    type="button"
                    className={`btn-ghost${showSafe ? " is-on" : ""}`}
                    onClick={() => setShowSafe(s => !s)}
                    title="Show the avatar and name safe zone (ctx.avoid)"
                  >
                    <Icon name="eye" size={13} />Safe zone
                  </button>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() => setSeedIdx(i => (i + 1) % SEEDS.length)}
                    title="Switch sample creator name (ctx.seed)"
                  >
                    Seed: {seed.split(" ")[0]}
                  </button>
                </>
              )}
            </div>
          </div>

          <div className={`pfx-stage-canvas${viewport === "all" ? " is-all" : ""}`}>
            {previewTargets.map(v => (
              isBg ? (
                <PreviewAppShell
                  key={v.id}
                  effect={live}
                  width={v.width}
                  height={v.height}
                  replayKey={replayKey}
                  onError={onPreviewError}
                  label={viewport === "all" ? v.label : null}
                />
              ) : (
                <PreviewBanner
                  key={v.id}
                  effect={live}
                  seed={seed}
                  width={v.width}
                  height={v.height}
                  replayKey={replayKey}
                  showSafe={showSafe}
                  onError={onPreviewError}
                  label={viewport === "all" ? v.label : null}
                />
              )
            ))}
          </div>

          {error && (
            <div className="pfx-studio-error" role="alert">
              <Icon name="warn" size={14} />
              <span>{error}</span>
            </div>
          )}
        </div>

        <div className="pfx-studio-editor">
          <div className="pfx-code-tabs" role="tablist" aria-label="Effect code tabs">
            {TABS.map(t => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                className={`pfx-code-tab${tab === t.id ? " active" : ""}`}
                onClick={() => setTab(t.id)}
              >
                {t.label}
                {t.id !== "guide" && tabFilled[t.id] && <span className="pfx-code-dot" aria-hidden="true" />}
              </button>
            ))}
            <div className="pfx-code-tabs-end">
              {tab !== "guide" && <span className="pfx-code-lines">{lineCount} {lineCount === 1 ? "line" : "lines"}</span>}
              <button type="button" className="btn-ghost pfx-prompt-btn" onClick={copyAgentUrl} title="Copy the single discovery URL an AI agent can fetch to see all endpoints, runtime docs, and live previews">
                <Icon name={copiedAgent ? "check" : "code"} size={13} />
                {copiedAgent ? "URL copied" : "Copy agent URL"}
              </button>
              <button type="button" className="btn-ghost pfx-prompt-btn" onClick={copyPrompt} title="Copy a ready-to-use prompt for an AI to write HTML, CSS, and JS for this studio">
                <Icon name={copiedPrompt ? "check" : "copy"} size={13} />
                {copiedPrompt ? "Prompt copied" : "Copy AI prompt"}
              </button>
            </div>
          </div>

          {tab === "guide" ? (
            <div className="pfx-guide">
              <div className="pfx-guide-grid">
                <div>
                  <h4>JS context (<code>ctx</code>)</h4>
                  <ul>
                    <li><code>ctx.root</code> — container element filling the banner</li>
                    <li><code>ctx.w</code>, <code>ctx.h</code> — banner width and height in px</li>
                    <li><code>ctx.avoid</code> — <code>{"{ x1, x2, y1, y2 }"}</code> avatar &amp; name safe zone</li>
                    <li><code>ctx.seed</code> — creator name string</li>
                    <li><code>ctx.rng(seed?)</code> — seeded random generator <code>() =&gt; 0..1</code></li>
                    <li><code>ctx.starPath(size)</code> — 4-point sparkle SVG path</li>
                    <li><code>ctx.reducedMotion</code> — respects OS reduced-motion setting</li>
                    <li><code>ctx.onCleanup(fn)</code> — cancel animation frames on unload</li>
                  </ul>
                </div>
                <div>
                  <h4>Theme CSS variables</h4>
                  <ul>
                    <li><code>var(--accent)</code>, <code>rgba(var(--accent-rgb), 0.3)</code></li>
                    <li><code>var(--glow)</code>, <code>rgba(var(--glow-rgb), 0.5)</code></li>
                    <li><code>var(--bg)</code>, <code>var(--surface)</code>, <code>var(--text)</code>, <code>var(--muted)</code></li>
                  </ul>
                  <h4>Tips</h4>
                  <p>
                    You don&rsquo;t need all three tabs — pure CSS effects work with just <strong>HTML + CSS</strong>.
                    Use <strong>All sizes</strong> in the preview above to check how your design adapts from wide desktop to compact mobile banners.
                    Press <kbd>Ctrl+S</kbd> to save.
                  </p>
                </div>
              </div>
            </div>
          ) : (
            <textarea
              className="pfx-code-area"
              value={codeValue}
              onChange={e => setCodeValue(e.target.value)}
              onKeyDown={onEditorKeyDown}
              placeholder={TABS.find(t => t.id === tab)?.placeholder}
              spellCheck={false}
              autoCapitalize="off"
              autoCorrect="off"
              aria-label={`${tab.toUpperCase()} code`}
            />
          )}
        </div>
      </div>
    </div>
  );
}
