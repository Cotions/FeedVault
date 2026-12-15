import { useEffect, useMemo, useRef, useState } from "react";
import Icon from "./Icon";
import CustomEffectFrame from "./CustomEffectFrame";
import { themeColors } from "../lib/theme";
import {
  isPresetThemeId, validateManifest, validatePack,
} from "../lib/vltPack";

const KIND_LABELS = {
  "profile-effect": "Profile effect",
  background: "Background",
  theme: "Theme",
  bundle: "Style bundle",
};

const BANK_FILTERS = [
  { id: "all", label: "All" },
  { id: "bundle", label: "Bundles" },
  { id: "profile-effect", label: "Effects" },
  { id: "background", label: "Backgrounds" },
  { id: "theme", label: "Themes" },
];

function ThemeSwatchPreview({ theme }) {
  const c = themeColors(theme);
  return (
    <div className="pack-theme-preview">
      <div className="pack-theme-swatches">
        <span className="theme-orb" style={{ "--orb-a": c["--glow"], "--orb-b": c["--accent"] }} />
        <span className="pack-swatch-chip" style={{ background: `linear-gradient(180deg, ${c["--accent-hover"]}, ${c["--accent"]})`, color: c["--on-accent"] }}>
          Button
        </span>
        <span className="pack-swatch-chip" style={{ background: c["--accent-light"], color: c["--accent-text"], border: `1px solid ${c["--accent"]}` }}>
          Highlight
        </span>
        <span className="pack-swatch-chip" style={{ background: c["--glow"], color: c["--on-glow"] }}>
          Glow
        </span>
      </div>
      <div className="pack-theme-meta">
        <strong>{theme.name}</strong>
        <span>{theme.base}</span>
      </div>
    </div>
  );
}

function EffectPreviewBox({ effect, kind, onError }) {
  if (kind === "background") {
    return (
      <div className="pfx-mock-app pack-preview-box" style={{ width: "100%", height: 170 }}>
        <div className="pfx">
          <CustomEffectFrame
            effect={effect}
            seed="app-bg"
            w={540}
            h={170}
            avoid={null}
            onError={onError}
          />
        </div>
        <div className="pfx-mock-app-head" aria-hidden="true">
          <span className="pfx-mock-dot" />
          <span className="pfx-mock-bar" style={{ width: 72 }} />
          <span className="pfx-mock-bar" style={{ width: 42, marginLeft: "auto" }} />
        </div>
        <div className="pfx-mock-app-body" aria-hidden="true">
          <div className="pfx-mock-app-side">
            <div className="pfx-mock-nav is-on" />
            <div className="pfx-mock-nav" />
            <div className="pfx-mock-nav" />
          </div>
          <div className="pfx-mock-app-grid">
            <div className="pfx-mock-tile" />
            <div className="pfx-mock-tile" />
            <div className="pfx-mock-tile" />
          </div>
        </div>
      </div>
    );
  }

  const avoid = { x1: 0, x2: 260, y1: 0, y2: 112 };
  return (
    <div className="pfx-mock-banner pack-preview-box" style={{ width: "100%", height: 148 }}>
      <div className="pfx">
        <CustomEffectFrame
          effect={effect}
          seed="Nova Atelier"
          w={540}
          h={148}
          avoid={avoid}
          onError={onError}
        />
      </div>
      <div className="pfx-mock-avatar" aria-hidden="true">N</div>
      <div className="pfx-mock-id">
        <div className="pfx-mock-name">Nova Atelier</div>
        <div className="pfx-mock-handle">@nova_atelier</div>
        <div className="pfx-mock-sub">142 posts &middot; 3 accounts</div>
      </div>
    </div>
  );
}

function findCollisions(pack, existingIds) {
  const hits = [];
  if (!pack || !existingIds) return hits;
  if (pack.kind === "profile-effect" && existingIds.effects?.has(pack.id)) {
    hits.push(`Profile effect "${pack.id}"`);
  } else if (pack.kind === "background" && existingIds.backgrounds?.has(pack.id)) {
    hits.push(`Background "${pack.id}"`);
  } else if (pack.kind === "theme" && existingIds.themes?.has(pack.id)) {
    hits.push(`Theme "${pack.id}"`);
  } else if (pack.kind === "bundle") {
    if (pack.payload.theme && existingIds.themes?.has(pack.payload.theme.id)) {
      hits.push(`Theme "${pack.payload.theme.id}"`);
    }
    if (pack.payload.background && existingIds.backgrounds?.has(pack.payload.background.id)) {
      hits.push(`Background "${pack.payload.background.id}"`);
    }
    if (pack.payload.profileEffect && existingIds.effects?.has(pack.payload.profileEffect.id)) {
      hits.push(`Profile effect "${pack.payload.profileEffect.id}"`);
    }
  }
  return hits;
}

function hasPresetThemeCollision(pack) {
  if (!pack) return false;
  if (pack.kind === "theme") return isPresetThemeId(pack.id);
  if (pack.kind === "bundle" && pack.payload.theme) return isPresetThemeId(pack.payload.theme.id);
  return false;
}

export default function PackImportModal({
  existingIds,
  onInstall,
  onClose,
  bankStorageKey = "fv:pack-bank-url",
}) {
  const [tab, setTab] = useState("file");
  const [rawJson, setRawJson] = useState("");
  const [pack, setPack] = useState(null);
  const [error, setError] = useState(null);
  const [previewErr, setPreviewErr] = useState(null);
  const [collisionMode, setCollisionMode] = useState("copy");
  const [activate, setActivate] = useState(true);
  const [installing, setInstalling] = useState(false);
  const [dragOver, setDragOver] = useState(false);

  const [bankUrl, setBankUrl] = useState(() => {
    try { return localStorage.getItem(bankStorageKey) || ""; } catch { return ""; }
  });
  const [bankLoading, setBankLoading] = useState(false);
  const [bankManifest, setBankManifest] = useState(null);
  const [bankFilter, setBankFilter] = useState("all");
  const [bankSearch, setBankSearch] = useState("");
  const [loadingEntryId, setLoadingEntryId] = useState(null);

  const fileInputRef = useRef(null);

  useEffect(() => {
    const onKey = e => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const collisions = useMemo(() => findCollisions(pack, existingIds), [pack, existingIds]);
  const presetThemeHit = useMemo(() => hasPresetThemeCollision(pack), [pack]);

  function loadPackJson(text) {
    setError(null);
    setPreviewErr(null);
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch (err) {
      setError(`Invalid JSON: ${err.message}`);
      return;
    }
    const res = validatePack(parsed);
    if (!res.ok) {
      setError(res.error);
      return;
    }
    setPack(res.pack);
  }

  function handleFile(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || "");
      setRawJson(text);
      loadPackJson(text);
    };
    reader.onerror = () => setError("Could not read that file.");
    reader.readAsText(file);
  }

  async function loadBank(e) {
    if (e) e.preventDefault();
    const url = bankUrl.trim();
    if (!url) {
      setError("Enter a Style Bank manifest.json URL.");
      return;
    }
    setError(null);
    setBankLoading(true);
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const validated = validateManifest(data, url);
      if (!validated.ok) {
        setError(validated.error);
        setBankManifest(null);
      } else {
        setBankManifest(validated.manifest);
        try { localStorage.setItem(bankStorageKey, url); } catch { /* ignore */ }
      }
    } catch (err) {
      setError(`Could not load bank manifest: ${err.message}`);
      setBankManifest(null);
    } finally {
      setBankLoading(false);
    }
  }

  async function openBankEntry(entry) {
    setError(null);
    setPreviewErr(null);
    if (entry.pack) {
      setPack(entry.pack);
      return;
    }
    if (!entry.url) {
      setError("Bank entry has no downloadable URL.");
      return;
    }
    setLoadingEntryId(entry.id);
    try {
      const res = await fetch(entry.url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const validated = validatePack(data);
      if (!validated.ok) {
        setError(validated.error);
      } else {
        setPack(validated.pack);
      }
    } catch (err) {
      setError(`Could not download "${entry.name}": ${err.message}`);
    } finally {
      setLoadingEntryId(null);
    }
  }

  const filteredBankPacks = useMemo(() => {
    if (!bankManifest) return [];
    const q = bankSearch.trim().toLowerCase();
    return bankManifest.packs.filter(p => {
      if (bankFilter !== "all" && p.kind !== bankFilter) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q)
        || p.hint.toLowerCase().includes(q)
        || p.author.toLowerCase().includes(q)
        || p.tags.some(t => t.includes(q))
      );
    });
  }, [bankManifest, bankFilter, bankSearch]);

  async function handleInstall() {
    if (!pack || installing) return;
    setInstalling(true);
    setError(null);
    try {
      await onInstall(pack, { collisionMode, activate });
      onClose();
    } catch (err) {
      setError(err?.message || "Failed to install pack.");
    } finally {
      setInstalling(false);
    }
  }

  return (
    <div className="modal-overlay" onClick={onClose} role="dialog" aria-modal="true" aria-label="Import style pack">
      <div className="modal pack-modal" onClick={e => e.stopPropagation()}>
        <div className="pack-modal-head">
          <div className="modal-title">
            <Icon name="layers" size={17} />
            Style Packs &amp; Bank
          </div>
          <button type="button" className="icon-btn-sm" onClick={onClose} aria-label="Close">
            <Icon name="close" size={15} />
          </button>
        </div>

        {!pack && (
          <div className="pack-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "file"}
              className={`pack-tab${tab === "file" ? " active" : ""}`}
              onClick={() => { setTab("file"); setError(null); }}
            >
              <Icon name="upload" size={14} />Import file / JSON
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "bank"}
              className={`pack-tab${tab === "bank" ? " active" : ""}`}
              onClick={() => { setTab("bank"); setError(null); }}
            >
              <Icon name="download" size={14} />Browse Style Bank
            </button>
          </div>
        )}

        {error && <div className="msg err" role="alert">{error}</div>}

        {pack ? (
          <div className="pack-preview-pane">
            <div className="pack-meta-head">
              <div>
                <div className="pack-meta-title">
                  <span className="pack-kind-badge">{KIND_LABELS[pack.kind]}</span>
                  <strong>{pack.name}</strong>
                  {pack.version && <span className="pack-version">v{pack.version}</span>}
                </div>
                {pack.hint && <p className="pack-meta-hint">{pack.hint}</p>}
                <div className="pack-meta-sub">
                  <span>id: <code>{pack.id}</code></span>
                  {pack.author && <span>by {pack.author}</span>}
                  {pack.tags.length > 0 && (
                    <span className="pack-tags">
                      {pack.tags.map(t => <span key={t} className="pack-tag">#{t}</span>)}
                    </span>
                  )}
                </div>
              </div>
              <button type="button" className="btn-ghost" onClick={() => { setPack(null); setPreviewErr(null); }}>
                <Icon name="back" size={13} />Back
              </button>
            </div>

            {previewErr && (
              <div className="msg err" role="alert">Preview error: {previewErr}</div>
            )}

            <div className="pack-preview-stack">
              {pack.kind === "theme" && (
                <ThemeSwatchPreview theme={{ id: pack.id, name: pack.name, ...pack.payload }} />
              )}
              {(pack.kind === "profile-effect" || pack.kind === "background") && (
                <EffectPreviewBox effect={pack.payload} kind={pack.kind} onError={setPreviewErr} />
              )}
              {pack.kind === "bundle" && (
                <>
                  {pack.payload.theme && <ThemeSwatchPreview theme={pack.payload.theme} />}
                  {pack.payload.background && (
                    <div className="pack-bundle-part">
                      <div className="pack-bundle-label">Background: {pack.payload.background.name}</div>
                      <EffectPreviewBox effect={pack.payload.background} kind="background" onError={setPreviewErr} />
                    </div>
                  )}
                  {pack.payload.profileEffect && (
                    <div className="pack-bundle-part">
                      <div className="pack-bundle-label">Profile effect: {pack.payload.profileEffect.name}</div>
                      <EffectPreviewBox effect={pack.payload.profileEffect} kind="profile-effect" onError={setPreviewErr} />
                    </div>
                  )}
                </>
              )}
            </div>

            {presetThemeHit && (
              <p className="pack-note">
                Built-in theme IDs cannot be overwritten; this theme will be saved with a custom ID.
              </p>
            )}

            {collisions.length > 0 && (
              <div className="pack-collision">
                <div className="pack-collision-title">
                  Already installed: {collisions.join(", ")}
                </div>
                <div className="pack-collision-opts">
                  <label>
                    <input
                      type="radio"
                      name="pack-collision"
                      checked={collisionMode === "overwrite"}
                      onChange={() => setCollisionMode("overwrite")}
                    />
                    Update existing
                  </label>
                  <label>
                    <input
                      type="radio"
                      name="pack-collision"
                      checked={collisionMode === "copy"}
                      onChange={() => setCollisionMode("copy")}
                    />
                    Install as a new copy
                  </label>
                </div>
              </div>
            )}

            <label className="pfx-setting pack-activate-check">
              <input
                type="checkbox"
                checked={activate}
                onChange={e => setActivate(e.target.checked)}
              />
              Apply immediately after installing
            </label>

            <div className="modal-actions">
              <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
              <button type="button" className="btn-primary" disabled={installing} onClick={handleInstall}>
                {installing ? "Installing…" : "Install pack"}
              </button>
            </div>
          </div>
        ) : tab === "file" ? (
          <div className="pack-file-pane">
            <div
              className={`pack-dropzone${dragOver ? " is-over" : ""}`}
              onDragOver={e => { e.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={e => {
                e.preventDefault();
                setDragOver(false);
                handleFile(e.dataTransfer.files?.[0]);
              }}
              onClick={() => fileInputRef.current?.click()}
            >
              <Icon name="upload" size={20} />
              <div>Drop a <code>.vlt-pack.json</code> file here, or click to browse</div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,application/json"
                style={{ display: "none" }}
                onChange={e => handleFile(e.target.files?.[0])}
              />
            </div>

            <div className="pack-paste-block">
              <label htmlFor="pack-json-input">Or paste pack JSON directly</label>
              <textarea
                id="pack-json-input"
                rows={6}
                spellCheck={false}
                placeholder='{"schema": "vlt-pack/v1", "id": "...", "kind": "profile-effect", ...}'
                value={rawJson}
                onChange={e => setRawJson(e.target.value)}
              />
              <div className="modal-actions">
                <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={!rawJson.trim()}
                  onClick={() => loadPackJson(rawJson)}
                >
                  Preview pack
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div className="pack-bank-pane">
            <form className="pack-bank-form" onSubmit={loadBank}>
              <input
                type="url"
                placeholder="https://raw.githubusercontent.com/<user>/vlt-styles/main/manifest.json"
                value={bankUrl}
                onChange={e => setBankUrl(e.target.value)}
                aria-label="Style Bank manifest URL"
              />
              <button type="submit" className="btn-primary" disabled={bankLoading}>
                {bankLoading ? "Loading…" : "Load bank"}
              </button>
            </form>

            {bankManifest ? (
              <>
                <div className="pack-bank-meta">
                  <strong>{bankManifest.name}</strong>
                  {bankManifest.description && <span>{bankManifest.description}</span>}
                </div>

                <div className="pack-bank-controls">
                  <div className="pack-bank-filters">
                    {BANK_FILTERS.map(f => (
                      <button
                        key={f.id}
                        type="button"
                        className={`pack-filter-chip${bankFilter === f.id ? " active" : ""}`}
                        onClick={() => setBankFilter(f.id)}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                  <input
                    type="search"
                    className="pack-bank-search"
                    placeholder="Filter by name, author, or tag…"
                    value={bankSearch}
                    onChange={e => setBankSearch(e.target.value)}
                    aria-label="Filter bank packs"
                  />
                </div>

                <div className="pack-bank-list">
                  {filteredBankPacks.length === 0 ? (
                    <div className="pack-bank-empty">No packs match your filter.</div>
                  ) : (
                    filteredBankPacks.map(entry => (
                      <button
                        key={entry.id}
                        type="button"
                        className="pack-bank-item"
                        disabled={loadingEntryId === entry.id}
                        onClick={() => openBankEntry(entry)}
                      >
                        <div className="pack-bank-item-head">
                          <span className="pack-kind-badge">{KIND_LABELS[entry.kind]}</span>
                          <span className="pack-bank-item-name">{entry.name}</span>
                          {entry.author && <span className="pack-bank-item-author">by {entry.author}</span>}
                        </div>
                        {entry.hint && <div className="pack-bank-item-hint">{entry.hint}</div>}
                        {entry.tags.length > 0 && (
                          <div className="pack-tags">
                            {entry.tags.map(t => <span key={t} className="pack-tag">#{t}</span>)}
                          </div>
                        )}
                      </button>
                    ))
                  )}
                </div>
              </>
            ) : (
              <p className="pack-note">
                Paste a <code>manifest.json</code> URL from a Vlt Style Bank repo to browse, preview, and install community effects, backgrounds, themes, and bundles.
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
