import { useEffect, useMemo, useState } from "react";
import Icon from "./Icon";
import EffectStudio from "./EffectStudio";
import PackImportModal from "./PackImportModal";
import "vlt-ui/styles/pack.css";
import {
  PRESETS, ROLES, DEFAULT_THEME_ID, PHOSPHOR_PINS, applyTheme, getActiveId, getActiveTheme,
  getCustomThemes, palette, saveCustomThemes, setActiveTheme, themeColors,
} from "../lib/theme";
import {
  useEffectPrefs, getAllEffects, getAllBackgrounds, getBackgroundById, getEffectById,
  setEffectsEnabled, setFallbackEffect,
  saveCustomEffect, deleteCustomEffect,
  setActiveBackground, saveCustomBackground, deleteCustomBackground,
} from "../lib/profileEffects";
import {
  BG_STARTER_TEMPLATES, BUILTIN_BACKGROUNDS, BUILTIN_EFFECTS, STARTER_TEMPLATES,
} from "../lib/effectBuiltins";
import {
  downloadPackFile, exportBundlePack, exportEffectPack, exportThemePack,
  isPresetThemeId, resolveUniqueId,
} from "../lib/vltPack";

// Which palette variable each pinnable role shows when left on auto.
const ROLE_VAR = {
  fill: "--accent", buttonText: "--on-accent", glow: "--glow",
  glowText: "--on-glow", highlight: "--accent-text",
};

function ThemeCard({ theme, active, onPick, onCopy, onEdit, onDelete, onExport }) {
  const c = themeColors(theme);
  // The whole card picks the theme on click; the art is the button keyboards
  // and screen readers use, so the action buttons are not nested inside it.
  return (
    <div className={`theme-card${active ? " active" : ""}`} onClick={onPick}>
      <button type="button" className="theme-card-art" aria-pressed={active} aria-label={`Use the ${theme.name} theme`}>
        <span className="theme-orb" style={{ "--orb-a": c["--glow"], "--orb-b": c["--accent"] }} />
        <span className="theme-sample" style={{ background: `linear-gradient(180deg, ${c["--accent-hover"]}, ${c["--accent"]})`, color: c["--on-accent"] }}>Aa</span>
        <span className="theme-sample-text" style={{ color: c["--accent-text"] }}>42</span>
      </button>
      <div className="theme-card-foot">
        <span className="theme-card-name">{theme.name}</span>
        <span className="theme-card-actions" onClick={e => e.stopPropagation()}>
          {onEdit && (
            <button type="button" className="icon-btn-sm" onClick={onEdit} title="Edit theme" aria-label={`Edit ${theme.name}`}>
              <Icon name="pencil" size={13} />
            </button>
          )}
          <button type="button" className="icon-btn-sm" onClick={onCopy} title="Duplicate as a custom theme" aria-label={`Duplicate ${theme.name}`}>
            <Icon name="copy" size={13} />
          </button>
          {onExport && (
            <button type="button" className="icon-btn-sm" onClick={onExport} title="Export theme pack (.json)" aria-label={`Export ${theme.name}`}>
              <Icon name="download" size={13} />
            </button>
          )}
          {onDelete && (
            <button type="button" className="icon-btn-sm danger" onClick={onDelete} title="Delete theme" aria-label={`Delete ${theme.name}`}>
              <Icon name="trash" size={13} />
            </button>
          )}
        </span>
      </div>
    </div>
  );
}

function ThemeEditor({ initial, onSave, onCancel }) {
  const [draft, setDraft] = useState(initial);

  // Paint the page live while editing. However the editor goes away (Save,
  // Cancel, another tab, leaving Settings) the saved theme is put back.
  useEffect(() => {
    applyTheme({ ...initial, id: initial.id || "draft" });
    return () => applyTheme(getActiveTheme());
  }, [initial]);

  function update(next) {
    setDraft(next);
    applyTheme({ ...next, id: next.id || "draft" });
  }

  const derived = palette({ base: draft.base });
  const current = palette(draft);

  return (
    <div className="theme-editor">
      <div className="theme-editor-head">
        <input
          type="text"
          value={draft.name}
          onChange={e => setDraft({ ...draft, name: e.target.value })}
          placeholder="Theme name"
          aria-label="Theme name"
          maxLength={32}
        />
      </div>

      <div className="theme-role">
        <label className="theme-role-swatch" style={{ background: draft.base }}>
          <input type="color" value={draft.base} aria-label="Base colour" onChange={e => update({ ...draft, base: e.target.value })} />
        </label>
        <div className="theme-role-label">
          <span>Base colour</span>
          <small>Everything below follows it unless pinned</small>
        </div>
      </div>

      {ROLES.map(r => {
        const pinned = !!draft[r.key];
        const value = current[ROLE_VAR[r.key]];
        return (
          <div key={r.key} className={`theme-role${pinned ? " pinned" : ""}`}>
            <label className="theme-role-swatch" style={{ background: value }}>
              <input type="color" value={value} aria-label={r.label} onChange={e => update({ ...draft, [r.key]: e.target.value })} />
            </label>
            <div className="theme-role-label">
              <span>{r.label}</span>
              <small>{r.hint}</small>
            </div>
            {pinned ? (
              <button type="button" className="btn-ghost" onClick={() => { const rest = { ...draft }; delete rest[r.key]; update(rest); }}
                      title={`Back to ${derived[ROLE_VAR[r.key]]}, worked out from the base colour`}>
                Use auto
              </button>
            ) : (
              <span className="theme-role-auto">auto</span>
            )}
          </div>
        );
      })}

      <div className="theme-preview" aria-hidden="true">
        <button type="button" className="btn-primary" tabIndex={-1}>Rescan now</button>
        <span className="side-badge">12 new</span>
        <span className="chip chip-new">unsaved</span>
        <span className="theme-preview-play"><Icon name="play" size={14} /></span>
        <span className="status-dot online" />
      </div>

      <div className="theme-editor-foot">
        <button type="button" className="btn-secondary" onClick={onCancel}>Cancel</button>
        <button type="button" className="btn-primary" onClick={() => onSave({ ...draft, name: draft.name.trim() || "Custom" })}>Save theme</button>
      </div>
    </div>
  );
}

function ProfileEffectsCard() {
  const prefs = useEffectPrefs();
  const [studio, setStudio] = useState(null);
  const allEffects = getAllEffects(prefs);
  const customEffects = prefs.custom || [];
  const picked = Object.keys(prefs.artists || {}).length;

  function openNew() {
    const blank = STARTER_TEMPLATES[0];
    setStudio({ name: "", hint: "", html: blank.html, css: blank.css, js: blank.js });
  }

  function duplicateEffect(eff) {
    setStudio({
      name: `${eff.name} copy`.slice(0, 40),
      hint: eff.hint || "",
      html: eff.html || "",
      css: eff.css || "",
      js: eff.js || "",
    });
  }

  async function handleSave(draft) {
    const saved = await saveCustomEffect(draft);
    if (!draft.id && prefs.enabled) setFallbackEffect(saved.id);
    setStudio(null);
  }

  return (
    <div className="card">
      <div className="theme-section-head">
        <div className="card-title">Profile effects</div>
        <button type="button" className="btn-secondary" onClick={openNew}>
          <Icon name="plus" size={14} />New effect
        </button>
      </div>

      <label className="pfx-setting">
        <input type="checkbox" checked={prefs.enabled} onChange={e => setEffectsEnabled(e.target.checked)} />
        Show decorative effects on creator banners
      </label>

      <div className="folder-row pfx-setting">
        <span>Default effect</span>
        <select
          className="sort-select"
          value={prefs.fallback}
          disabled={!prefs.enabled}
          onChange={e => setFallbackEffect(e.target.value)}
        >
          {allEffects.map(e => <option key={e.id} value={e.id}>{e.name}{e.custom ? " (Custom)" : ""}</option>)}
          <option value="none">None</option>
        </select>
      </div>

      <div className="pfx-list">
        {BUILTIN_EFFECTS.map(eff => (
          <div key={eff.id} className={`pfx-card${prefs.fallback === eff.id && prefs.enabled ? " active" : ""}`}>
            <button
              type="button"
              className="pfx-card-main"
              disabled={!prefs.enabled}
              onClick={() => setFallbackEffect(eff.id)}
            >
              <span className="pfx-card-name"><Icon name="sparkle" size={13} />{eff.name}</span>
              <span className="pfx-card-hint">{eff.hint}</span>
            </button>
            <span className="pfx-card-actions">
              <button
                type="button"
                className="icon-btn-sm"
                onClick={() => duplicateEffect(eff)}
                title="Duplicate & tweak in Effect Studio"
                aria-label={`Duplicate ${eff.name}`}
              >
                <Icon name="copy" size={13} />
              </button>
              <button
                type="button"
                className="icon-btn-sm"
                onClick={() => downloadPackFile(exportEffectPack(eff, "profile-effect"))}
                title="Export effect pack (.json)"
                aria-label={`Export ${eff.name}`}
              >
                <Icon name="download" size={13} />
              </button>
            </span>
          </div>
        ))}
      </div>

      {customEffects.length > 0 && (
        <>
          <div className="card-title card-title-mine">Your effects</div>
          <div className="pfx-list">
            {customEffects.map(eff => (
              <div key={eff.id} className={`pfx-card${prefs.fallback === eff.id && prefs.enabled ? " active" : ""}`}>
                <button
                  type="button"
                  className="pfx-card-main"
                  disabled={!prefs.enabled}
                  onClick={() => setFallbackEffect(eff.id)}
                >
                  <span className="pfx-card-name"><Icon name="code" size={13} />{eff.name}</span>
                  <span className="pfx-card-hint">{eff.hint || "Custom HTML/CSS/JS effect"}</span>
                </button>
                <span className="pfx-card-actions">
                  <button
                    type="button"
                    className="icon-btn-sm"
                    onClick={() => setStudio(eff)}
                    title="Edit in Effect Studio"
                    aria-label={`Edit ${eff.name}`}
                  >
                    <Icon name="pencil" size={13} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn-sm"
                    onClick={() => duplicateEffect(eff)}
                    title="Duplicate effect"
                    aria-label={`Duplicate ${eff.name}`}
                  >
                    <Icon name="copy" size={13} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn-sm"
                    onClick={() => downloadPackFile(exportEffectPack(eff, "profile-effect"))}
                    title="Export effect pack (.json)"
                    aria-label={`Export ${eff.name}`}
                  >
                    <Icon name="download" size={13} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn-sm danger"
                    onClick={() => deleteCustomEffect(eff.id)}
                    title="Delete effect"
                    aria-label={`Delete ${eff.name}`}
                  >
                    <Icon name="trash" size={13} />
                  </button>
                </span>
              </div>
            ))}
          </div>
        </>
      )}

      <p className="page-lede theme-note">
        Pick a different effect for one creator with the sparkle button on their banner, or duplicate any effect to tweak its HTML, CSS, and JS live.
        {picked > 0 && ` ${picked} creator${picked === 1 ? " has" : "s have"} their own pick.`}
      </p>

      {studio && (
        <EffectStudio
          initial={studio}
          onSave={handleSave}
          onCancel={() => setStudio(null)}
        />
      )}
    </div>
  );
}

function AppBackgroundCard() {
  const prefs = useEffectPrefs();
  const [studio, setStudio] = useState(null);
  const active = prefs.background || "cyber-rain";
  const customBgs = prefs.custom_backgrounds || [];

  function openNew() {
    const blank = BG_STARTER_TEMPLATES[0];
    setStudio({ name: "", hint: "", html: blank.html, css: blank.css, js: blank.js });
  }

  function duplicateBg(bg) {
    setStudio({
      name: `${bg.name} copy`.slice(0, 40),
      hint: bg.hint || "",
      html: bg.html || "",
      css: bg.css || "",
      js: bg.js || "",
    });
  }

  async function handleSave(draft) {
    await saveCustomBackground(draft, { activate: true });
    setStudio(null);
  }

  return (
    <div className="card">
      <div className="theme-section-head">
        <div className="card-title">App background</div>
        <button type="button" className="btn-secondary" onClick={openNew}>
          <Icon name="plus" size={14} />New background
        </button>
      </div>

      <div className="pfx-list">
        {BUILTIN_BACKGROUNDS.map(bg => (
          <div key={bg.id} className={`pfx-card${active === bg.id ? " active" : ""}`}>
            <button type="button" className="pfx-card-main" onClick={() => setActiveBackground(bg.id)}>
              <span className="pfx-card-name"><Icon name="sparkle" size={13} />{bg.name}</span>
              <span className="pfx-card-hint">{bg.hint}</span>
            </button>
            <span className="pfx-card-actions">
              <button
                type="button"
                className="icon-btn-sm"
                onClick={() => duplicateBg(bg)}
                title="Duplicate & tweak in Background Studio"
                aria-label={`Duplicate ${bg.name}`}
              >
                <Icon name="copy" size={13} />
              </button>
              <button
                type="button"
                className="icon-btn-sm"
                onClick={() => downloadPackFile(exportEffectPack(bg, "background"))}
                title="Export background pack (.json)"
                aria-label={`Export ${bg.name}`}
              >
                <Icon name="download" size={13} />
              </button>
            </span>
          </div>
        ))}
        <div className={`pfx-card${active === "none" ? " active" : ""}`}>
          <button type="button" className="pfx-card-main" onClick={() => setActiveBackground("none")}>
            <span className="pfx-card-name">Solid (none)</span>
            <span className="pfx-card-hint">Clean flat dark background with no animation</span>
          </button>
        </div>
      </div>

      {customBgs.length > 0 && (
        <>
          <div className="card-title card-title-mine">Your backgrounds</div>
          <div className="pfx-list">
            {customBgs.map(bg => (
              <div key={bg.id} className={`pfx-card${active === bg.id ? " active" : ""}`}>
                <button type="button" className="pfx-card-main" onClick={() => setActiveBackground(bg.id)}>
                  <span className="pfx-card-name"><Icon name="code" size={13} />{bg.name}</span>
                  <span className="pfx-card-hint">{bg.hint || "Custom HTML/CSS/JS background"}</span>
                </button>
                <span className="pfx-card-actions">
                  <button type="button" className="icon-btn-sm" onClick={() => setStudio(bg)} title="Edit in Background Studio" aria-label={`Edit ${bg.name}`}>
                    <Icon name="pencil" size={13} />
                  </button>
                  <button type="button" className="icon-btn-sm" onClick={() => duplicateBg(bg)} title="Duplicate background" aria-label={`Duplicate ${bg.name}`}>
                    <Icon name="copy" size={13} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn-sm"
                    onClick={() => downloadPackFile(exportEffectPack(bg, "background"))}
                    title="Export background pack (.json)"
                    aria-label={`Export ${bg.name}`}
                  >
                    <Icon name="download" size={13} />
                  </button>
                  <button type="button" className="icon-btn-sm danger" onClick={() => deleteCustomBackground(bg.id)} title="Delete background" aria-label={`Delete ${bg.name}`}>
                    <Icon name="trash" size={13} />
                  </button>
                </span>
              </div>
            ))}
          </div>
        </>
      )}

      <p className="page-lede theme-note">
        Switches the live backdrop behind the whole app immediately. Duplicate any built-in background (including Glyph Rain) to tweak its HTML, CSS, and JS in the Studio.
      </p>

      {studio && (
        <EffectStudio
          mode="background"
          initial={studio}
          onSave={handleSave}
          onCancel={() => setStudio(null)}
        />
      )}
    </div>
  );
}

/* Settings → Appearance: preset and custom accent themes, per browser. */
export default function AppearanceSettings() {
  const prefs = useEffectPrefs();
  const [custom,   setCustom]   = useState(getCustomThemes);
  const [activeId, setActiveId] = useState(getActiveId);
  const [editing,  setEditing]  = useState(null);
  const [error,    setError]    = useState(null);
  const [packModalOpen, setPackModalOpen] = useState(false);

  const existingIds = useMemo(() => ({
    themes: new Set(custom.map(t => t.id)),
    backgrounds: new Set((prefs.custom_backgrounds || []).map(b => b.id)),
    effects: new Set((prefs.custom || []).map(e => e.id)),
  }), [custom, prefs.custom, prefs.custom_backgrounds]);

  function pick(theme) {
    setError(setActiveTheme(theme) ? null : "This browser did not let FeedVlt save the theme; it lasts until the page reloads.");
    setActiveId(theme.id);
  }

  function copyOf(theme) {
    const rest = { ...theme };
    delete rest.id;
    const pins = theme.id === DEFAULT_THEME_ID ? PHOSPHOR_PINS : {};
    setEditing({ ...rest, ...pins, name: `${theme.name} copy`.slice(0, 32) });
  }

  // Both start from what is stored now, not from this page's copy, so a
  // theme saved from another tab is not written over.
  function save(theme) {
    const t = theme.id ? theme : { ...theme, id: `c-${Date.now().toString(36)}` };
    const stored = getCustomThemes();
    const list = stored.some(c => c.id === t.id) ? stored.map(c => (c.id === t.id ? t : c)) : [...stored, t];
    if (!saveCustomThemes(list)) {
      setError("This browser did not let FeedVlt save the theme (storage full or blocked).");
      return;
    }
    setCustom(getCustomThemes());
    setEditing(null);
    pick(t);
  }

  function remove(theme) {
    saveCustomThemes(getCustomThemes().filter(c => c.id !== theme.id));
    setCustom(getCustomThemes());
    if (activeId === theme.id) pick(PRESETS[0]);
  }

  function installThemeItem(item, collisionMode, activate) {
    const stored = getCustomThemes();
    const taken = new Set([...PRESETS.map(p => p.id), ...stored.map(t => t.id)]);
    const id = isPresetThemeId(item.id) || (collisionMode === "copy" && stored.some(t => t.id === item.id))
      ? resolveUniqueId(item.id, taken)
      : item.id;
    const nextTheme = { ...item, id };
    const list = stored.some(c => c.id === id)
      ? stored.map(c => (c.id === id ? nextTheme : c))
      : [...stored, nextTheme];
    if (!saveCustomThemes(list)) {
      throw new Error("This browser did not let FeedVlt save the theme (storage full or blocked).");
    }
    setCustom(getCustomThemes());
    if (activate) pick(nextTheme);
  }

  async function installEffectItem(item, kind, collisionMode, activate) {
    const existingList = kind === "background" ? getAllBackgrounds(prefs) : getAllEffects(prefs);
    const builtinIds = new Set((kind === "background" ? BUILTIN_BACKGROUNDS : BUILTIN_EFFECTS).map(x => x.id));
    const customIds = new Set((kind === "background" ? (prefs.custom_backgrounds || []) : (prefs.custom || [])).map(x => x.id));
    const taken = new Set(existingList.map(x => x.id));
    const id = builtinIds.has(item.id) || (collisionMode === "copy" && customIds.has(item.id))
      ? resolveUniqueId(item.id, taken)
      : item.id;
    const draft = { id, name: item.name, hint: item.hint || "", html: item.html || "", css: item.css || "", js: item.js || "" };
    if (kind === "background") {
      await saveCustomBackground(draft, { activate });
    } else {
      const saved = await saveCustomEffect(draft);
      if (activate) {
        setEffectsEnabled(true);
        setFallbackEffect(saved.id);
      }
    }
  }

  async function handleInstallPack(pack, { collisionMode, activate }) {
    if (pack.kind === "theme") {
      installThemeItem({ id: pack.id, name: pack.name, ...pack.payload }, collisionMode, activate);
    } else if (pack.kind === "profile-effect" || pack.kind === "background") {
      await installEffectItem({ id: pack.id, name: pack.name, hint: pack.hint, ...pack.payload }, pack.kind, collisionMode, activate);
    } else if (pack.kind === "bundle") {
      if (pack.payload.theme) {
        installThemeItem(pack.payload.theme, collisionMode, activate);
      }
      if (pack.payload.background) {
        await installEffectItem(pack.payload.background, "background", collisionMode, activate);
      }
      if (pack.payload.profileEffect) {
        await installEffectItem(pack.payload.profileEffect, "profile-effect", collisionMode, activate);
      }
    }
  }

  function handleExportBundle() {
    const activeTheme = getActiveTheme();
    const activeBg = prefs.background && prefs.background !== "none" ? getBackgroundById(prefs.background, prefs) : null;
    const activeFx = prefs.enabled && prefs.fallback && prefs.fallback !== "none" ? getEffectById(prefs.fallback, prefs) : null;
    const bundle = exportBundlePack({
      name: `${activeTheme.name} Style`,
      hint: "Exported theme, background, and profile effect bundle",
      theme: activeTheme,
      background: activeBg,
      profileEffect: activeFx,
    });
    downloadPackFile(bundle);
  }

  return (
    <>
    {!editing && (
      <div className="card pack-bar-card">
        <div className="pack-bar">
          <div>
            <div className="card-title">Style packs &amp; bank</div>
            <p className="page-lede pack-bar-lede">
              Import or export portable <code>vlt-pack/v1</code> themes, backgrounds, profile effects, and bundles — or browse a Style Bank repo.
            </p>
          </div>
          <div className="pack-bar-actions">
            <button type="button" className="btn-secondary" onClick={handleExportBundle}>
              <Icon name="download" size={14} />Export current style
            </button>
            <button type="button" className="btn-primary" onClick={() => setPackModalOpen(true)}>
              <Icon name="layers" size={14} />Import / Style Bank
            </button>
          </div>
        </div>
      </div>
    )}

    <div className="card">
      <div className="theme-section-head">
        <div className="card-title">Themes</div>
        {!editing && (
          <button type="button" className="btn-secondary" onClick={() => copyOf(getActiveTheme())}>
            <Icon name="plus" size={14} />Create theme
          </button>
        )}
      </div>

      {error && <div className="msg err" role="alert">{error}</div>}
      {editing ? (
        <ThemeEditor key={editing.id || "new"} initial={editing} onSave={save} onCancel={() => setEditing(null)} />
      ) : (
        <>
          <div className="theme-grid">
            {PRESETS.map(t => (
              <ThemeCard
                key={t.id}
                theme={t}
                active={t.id === activeId}
                onPick={() => pick(t)}
                onCopy={() => copyOf(t)}
                onExport={() => downloadPackFile(exportThemePack(t))}
              />
            ))}
          </div>

          {custom.length > 0 && (
            <>
              <div className="card-title card-title-mine">Your themes</div>
              <div className="theme-grid">
                {custom.map(t => (
                  <ThemeCard
                    key={t.id}
                    theme={t}
                    active={t.id === activeId}
                    onPick={() => pick(t)}
                    onCopy={() => copyOf(t)}
                    onEdit={() => setEditing(t)}
                    onExport={() => downloadPackFile(exportThemePack(t))}
                    onDelete={() => remove(t)}
                  />
                ))}
              </div>
            </>
          )}

          <p className="page-lede theme-note">
            Themes recolour icons, buttons and highlights in this browser; duplicate one to pin each part&rsquo;s colour.
          </p>
        </>
      )}
    </div>
    {!editing && <AppBackgroundCard />}
    {!editing && <ProfileEffectsCard />}
    {packModalOpen && (
      <PackImportModal
        existingIds={existingIds}
        onInstall={handleInstallPack}
        onClose={() => setPackModalOpen(false)}
      />
    )}
    </>
  );
}
