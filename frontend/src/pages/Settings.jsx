import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { getConfig, saveConfig, browse, startJob, saveToolPaths, saveInstaloaderSettings, saveSettings, cleanInfoJsonCookies, getDownloaders, checkDownloaders, saveSourceDefaults, createPreset, updatePreset, deletePreset, saveProfileOnlyPlatforms, getSources, updateSource } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { useJobs, ENDED, SLIM_KIND, slimJobs } from "../lib/jobs";
import { useToast } from "../lib/toast";
import { JobLog } from "./Jobs";
import { fmtAgo, fmtBytes, fmtFullDate, platformLabel, plural } from "../lib/fmt";
import { PRESETS_MAX, PRESET_NAME_MAX, followers as presetFollowers, formError, formOf, optionsOf, presetLine, sameOptions } from "../lib/sourceOptions";
import { refreshPresets } from "../lib/presetCatalog";
import { sourceName } from "../lib/sources";
import { OptionsSheet } from "../components/SettingsForm";
import { StarterPrompt } from "../components/PresetPicker";
import { MAX_LINK_LABEL, MAX_LINK_LABELS, linkSite } from "../lib/links";
import { NoFfmpeg, SourceOptions, ToolBadge } from "../components/Sources";
import PlatformIcon from "../components/PlatformIcon";
import HelpTip from "../components/HelpTip";
import Icon from "../components/Icon";
import PathText from "../components/PathText";
import ConfirmDialog from "../components/ConfirmDialog";
import DiscardDialog from "../components/DiscardDialog";
import { useUnsaved } from "../lib/unsaved";
import AppearanceSettings from "../components/AppearanceSettings";
import ProfileSettings from "../components/ProfileSettings";
import BrowserPick from "../components/BrowserPick";
import { cookiesFix, cookiesSession } from "../lib/browserProfiles";
import { reloadOpenLinks, setOpenDefault, useOpenLinks } from "../lib/openLinks";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { Stars } from "../components/Rating";
import { bandsProblem, DEFAULT_RATING_COLORS, MAX_RATING, starsShort, withBand } from "../lib/rating";

/* A card tells the page whether it holds unsaved edits (``onDirty(name,
   dirty)``), so leaving Settings asks first (QA pass 3); a card that goes
   (saved: remounted on the new config) takes its edits with it. */
function useReportDirty(onDirty, name, dirty) {
  useEffect(() => { onDirty?.(name, dirty); }, [onDirty, name, dirty]);
  useEffect(() => () => onDirty?.(name, false), [onDirty, name]);
}

function sameList(a, b) {
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

function RootsEditor({ saved, onSaved, msg, setMsg, onDirty }) {
  const { start, running } = useScan();
  const [roots,    setRoots]    = useState(saved);
  const [typed,    setTyped]    = useState("");
  const [picking,  setPicking]  = useState(false);
  const [saving,   setSaving]   = useState(false);

  const dirty = !sameList(roots, saved);
  useReportDirty(onDirty, "Media roots", dirty || !!typed.trim());

  function add(path) {
    const p = (path || "").trim();
    if (!p) return;
    setRoots(r => (r.includes(p) ? r : [...r, p]));
    setMsg(null);
  }

  async function pick() {
    setPicking(true);
    setMsg(null);
    try {
      const r = await browse();
      if (r?.path) add(r.path);
    } catch (e) {
      setMsg({ ok: false, text: `Folder picker failed: ${e.message}. Type the path instead.` });
    } finally {
      setPicking(false);
    }
  }

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveConfig(roots);
      if (r?.ok) {
        setRoots(r.config?.media_roots ?? roots);
        onSaved();
        setMsg({ ok: true, text: "Saved. Rescan to index the folders." });
      } else {
        setMsg({ ok: false, text: r?.error || "Save failed." });
      }
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title-row">
        <div className="card-title">Media roots</div>
        <HelpTip text="Point FeedVault at wherever your download tool writes; subfolders are scanned too. Scanning never modifies them; only deleting from FeedVault moves files, into the trash." />
      </div>
      {roots.length === 0 ? (
        <div className="roots-empty">No media roots yet. Add the folders your download tool writes to below: FeedVault reads them, subfolders too, and never changes them.</div>
      ) : (
        <ul className="roots-list">
          {roots.map(r => (
            <li key={r} className="root-row">
              <Icon name="folder" size={15} className="root-icon" />
              <PathText path={r} what="Media root" className="root-path" />
              {!saved.includes(r) && <span className="chip chip-new">unsaved</span>}
              <button
                type="button"
                className="del-btn del-btn-danger"
                onClick={() => { setRoots(list => list.filter(x => x !== r)); setMsg(null); }}
                aria-label={`Remove ${r}`}
                title="Remove"
              >
                <Icon name="trash" size={15} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <form
        className="folder-row"
        onSubmit={e => { e.preventDefault(); add(typed); setTyped(""); }}
      >
        <input
          type="text"
          placeholder="/path/to/downloads"
          aria-label="Folder path to add"
          value={typed}
          onChange={e => setTyped(e.target.value)}
        />
        <button type="submit" className="btn-secondary" disabled={!typed.trim()}>
          <Icon name="plus" size={14} />Add
        </button>
        <button type="button" className="btn-secondary" onClick={pick} disabled={picking}>
          <Icon name="folder" size={14} />{picking ? "Waiting for picker…" : "Browse…"}
        </button>
      </form>

      <div className="settings-actions">
        {/* Only once the list changed: a greyed Save beside Rescan read as broken. */}
        {(dirty || saving) && (
          <button type="button" className="btn-primary" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save"}
          </button>
        )}
        {dirty && (
          <button type="button" className="btn-ghost" onClick={() => { setRoots(saved); setMsg(null); }}>
            Discard changes
          </button>
        )}
        <div className="page-head-spacer" />
        <button type="button" className="btn-secondary" onClick={start} disabled={running}>
          <Icon name="refresh" size={14} className={running ? "spin" : ""} />
          {running ? "Scanning…" : "Rescan now"}
        </button>
      </div>
      {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role={msg.ok ? "status" : "alert"}>{msg.text}</div>}
    </div>
  );
}

function LastScan() {
  const { status, running } = useScan();
  const last = status?.last;
  return (
    <div className="card">
      <div className="card-title">Last scan</div>
      {running && <div className="msg ok scan-running"><Icon name="refresh" size={13} className="spin" /> A scan is running…</div>}
      {!last ? (
        <div className="dim">{running ? "" : "No scan has run yet."}</div>
      ) : (
        <>
          <div className="kv-row">
            <span className="kv-key">finished</span>
            <span className="kv-val" title={fmtFullDate(last.finished_at)}>
              {last.finished_at ? fmtAgo(last.finished_at) : "—"}
              {last.started_at && last.finished_at ? <span className="dim"> · took {Math.max(0, last.finished_at - last.started_at)}s</span> : null}
            </span>
          </div>
          <div className="scan-counts">
            {[["added", last.added], ["updated", last.updated], ["missing", last.missing], ["unmatched", last.unmatched]].map(([k, v]) => (
              <div key={k} className="scan-count"><span className="mono">{v ?? 0}</span><span>{k}</span></div>
            ))}
          </div>
          {last.errors?.length > 0 && (
            <>
              <div className="card-title card-title-sub">{last.errors.length} error{last.errors.length === 1 ? "" : "s"}</div>
              <ul className="scan-errors-list">
                {last.errors.map((e, i) => (
                  <li key={i}><code title={e.path}>{e.path}</code><span>{e.error}</span></li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  );
}

/* A command to run yourself (an install or an update FeedVault cannot do),
   with a copy button. Never run from here. */
function CopyCommand({ command }) {
  const toast = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      toast("Copied.");
    } catch {
      toast("Could not copy; select the command instead.", "err");
    }
  }
  return (
    <span className="dl-command">
      <code>{command}</code>
      <button type="button" className="del-btn" onClick={copy} aria-label={`Copy ${command}`} title="Copy">
        <Icon name="copy" size={14} />
      </button>
    </span>
  );
}

// A login with no saved session: the command that makes one.
function LoginStatus({ login }) {
  return <span className="dl-warn">no saved session for <b>{login.user}</b>: run <CopyCommand command={`instaloader --login ${login.user}`} /></span>;
}

function JobStatus({ job, what }) {
  if (!job) return null;
  const running = !ENDED.has(job.state);
  return (
    <span className={`tool-status${job.state === "done" ? " is-ok" : running ? "" : " is-err"}`}
          title={job.ended_at ? `${fmtFullDate(job.ended_at)}${job.result?.line ? `\n${job.result.line}` : ""}` : undefined}>
      {running ? <><Icon name="refresh" size={12} className="spin" /> {job.state === "queued" ? `${what} queued (waits for its tool's other jobs)` : `${what}…`}</>
        : <>{what}: {job.message || job.state}{job.ended_at ? <span className="dim"> · {fmtAgo(job.ended_at)}</span> : null}</>}
    </span>
  );
}

/* One tool, one line: its name, what it syncs, how it is installed, its
   version against PyPI's and its login (#237). It unfolds to the path to
   run it from, the Test and Update jobs (read from the shared jobs poll,
   so they survive leaving the page) and its login and pace (``children``).
   A tool with something to fix starts open, and so does one linked to
   (/settings#login-gallery-dl). */
function DownloaderRow({ info, saved, test, update, onSaved, shownLog, showLog, onDirty, sites, login, children }) {
  const { started } = useJobs();
  const [path,   setPath]   = useState(saved || "");
  const [saving, setSaving] = useState(false);
  const [msg,    setMsg]    = useState(null);
  const dirty = path.trim() !== (saved || "");
  const tool = info.tool;
  useReportDirty(onDirty, `The path to ${tool}`, dirty);
  const testing  = test && !ENDED.has(test.state);
  const updating = update && !ENDED.has(update.state);

  async function run(kind) {
    setMsg(null);
    try {
      const r = await startJob(kind, { tool });
      if (r?.ok) { started(r.job); showLog(r.job.id); }
      else setMsg({ ok: false, text: r?.error || "Could not start it." });
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    }
  }

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveToolPaths({ [tool]: path.trim() });
      if (r?.ok) onSaved();
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    } finally {
      setSaving(false);
    }
  }

  const latest = info.latest;
  const logJob = [test, update].find(j => j && j.id === shownLog);
  const fold = `tool:${tool}`;
  const problem = !info.version || !!cookiesFix(info) || (info.login?.mode === "login" && !info.login.session_file);
  const ref = useRef(null);
  const location = useLocation();
  useLayoutEffect(() => {
    if (location.hash === `#login-${tool}` && ref.current) {
      ref.current.open = true;
      ref.current.scrollIntoView({ block: "start" });
    }
  }, [location.hash, location.key, tool]);
  return (
    <li className="dl-item" id={`login-${tool}`}>
      <details className="dl-row" ref={ref} open={problem || openFolds.has(fold) || undefined}
                onToggle={e => { if (e.currentTarget.open) openFolds.add(fold); else openFolds.delete(fold); }}>
        <summary className="dl-head">
          <Icon name="chevDown" size={14} className="settings-more-chev" />
          <code className="tool-name">{tool}</code>
          <span className={`tool-status${info.version ? " is-ok" : " is-err"}`}>
            {info.version || (info.found ? info.version_error || "no version" : info.path_error || "not found")}
          </span>
          {latest?.version && info.outdated && (
            <span className="chip dl-outdated" title={`checked ${fmtAgo(latest.checked_at)}`}>update available: {latest.version}</span>
          )}
          <span className="dim dl-sum">{[sites, login].filter(Boolean).join(" · ")}</span>
        </summary>
        <div className="dl-body">
          <div className="dl-actions">
            {/* Not found: the line above says so already, no "missing" chip too (#296). */}
            {info.install !== "missing" && <span className={`chip dl-install dl-install-${info.install}`}>{info.install}</span>}
            {latest && (latest.version
              ? (!info.outdated && <span className="dim dl-latest" title={`checked ${fmtAgo(latest.checked_at)}`}>latest {latest.version}{info.outdated === false ? " · up to date" : ""}</span>)
              : <span className="dim dl-latest" title={latest.error}>could not check PyPI</span>)}
            <div className="page-head-spacer" />
            {tool !== "ffmpeg" && (
              <button type="button" className="btn-secondary" onClick={() => run("tool-test")} disabled={!info.found || testing}
                      title="Run it once on a public item with its sync's login, to see whether it works">
                <Icon name="play" size={13} />Test
              </button>
            )}
            {info.update.possible && (
              <button type="button" className="btn-secondary" onClick={() => run("tool-update")} disabled={updating}
                      title={info.update.command}>
                <Icon name="arrowUp" size={13} />Update
              </button>
            )}
          </div>
          {/* Where it was found, when the field below does not already say it. */}
          {info.path && (info.path !== (saved || "") || info.real_path) && (
            <div className="kv-row">
              <span className="kv-key">found</span>
              <span className="kv-val">
                <code title={info.real_path ? `links to ${info.real_path}` : undefined}>{info.path}</code>
                {info.real_path && <span className="dim"> → <code>{info.real_path}</code></span>}
              </span>
            </div>
          )}
          {/* The login itself is in the line and in the form below; a login
              with no saved session says what to run. */}
          {info.login?.mode === "login" && !info.login.session_file && (
            <div className="kv-row">
              <span className="kv-key">login</span>
              <span className="kv-val"><LoginStatus login={info.login} /></span>
            </div>
          )}
          {cookiesFix(info) && (
            <div className="kv-row">
              <span className="kv-key">cookies</span>
              <span className="kv-val dl-update">
                <span className="dl-warn">
                  browser_cookie3 is not installed: {tool} cannot read {info.login.browser}&rsquo;s cookies without it, and
                  its syncs will fail. Run
                </span>
                <CopyCommand command={cookiesFix(info)} />
              </span>
            </div>
          )}
          {!info.found && info.install_hint && (
            <div className="kv-row">
              <span className="kv-key">install</span>
              <span className="kv-val"><CopyCommand command={info.install_hint} /></span>
            </div>
          )}
          {info.found && !info.update.possible && (
            <div className="kv-row">
              <span className="kv-key">update</span>
              {/* Why FeedVault cannot run it is the same long line for each
                  tool: in the title once a command is there to copy. */}
              <span className="kv-val dl-update" title={info.update.command ? info.update.reason : undefined}>
                {info.update.command ? <CopyCommand command={info.update.command} /> : <span className="dim">{info.update.reason}</span>}
              </span>
            </div>
          )}
          {(test || update) && (
            <div className="dl-jobs">
              <JobStatus job={test} what="test" />
              <JobStatus job={update} what="update" />
              {[test, update].filter(Boolean).map(j => (
                <button key={j.id} type="button" className="btn-ghost" onClick={() => showLog(shownLog === j.id ? null : j.id)}>
                  {shownLog === j.id ? "Hide log" : `${j.kind === "tool-test" ? "Test" : "Update"} log`}
                </button>
              ))}
            </div>
          )}
          {logJob && <JobLog key={logJob.id} jobId={logJob.id} />}
          <form className="tool-path" onSubmit={e => { e.preventDefault(); if (dirty) save(); }}>
            <input
              type="text"
              placeholder={info.found && !saved ? `Found on PATH; or the path to ${tool}` : `Path to ${tool}`}
              aria-label={`Path to ${tool}`}
              value={path}
              onChange={e => { setPath(e.target.value); setMsg(null); }}
            />
            {dirty && <button type="submit" className="btn-secondary" disabled={saving}>{saving ? "Saving…" : "Save"}</button>}
          </form>
          {msg && <div className={`msg ${msg.ok ? "ok" : "err"} tool-msg`} role="alert">{msg.text}</div>}
          {children}
        </div>
      </details>
    </li>
  );
}

/* Settings → Tools → Downloaders: what each tool is, and what to do about
   it. A failed sync links here (#downloaders). ``logins``: by tool, its
   few words for the line ({ sites, login }) and its login form. */
function DownloadersCard({ saved, onSaved, onDirty, logins = {} }) {
  const { list } = useJobs();
  const location = useLocation();
  const { data, error, reload } = useApi(getDownloaders);
  const [busy,    setBusy]    = useState(null);    // "check" | "updates"
  const [msg,     setMsg]     = useState(null);
  const [shownLog, setShownLog] = useState(null);
  const ref = useRef(null);

  // The newest test and update of each tool (the list is newest first).
  const tests = {}, updates = {};
  for (const j of list?.jobs || []) {
    const into = j.kind === "tool-test" ? tests : j.kind === "tool-update" ? updates : null;
    if (into && !(j.params.tool in into)) into[j.params.tool] = j;
  }
  // An update that has ended: the backend found its tool again, show it.
  const updated = Object.values(updates).filter(j => ENDED.has(j.state)).map(j => j.id).join(",");
  const seen = useRef(updated);
  useEffect(() => {
    if (updated !== seen.current) { seen.current = updated; reload(); }
  }, [updated, reload]);

  const loaded = !!data;
  useEffect(() => {
    if (loaded && location.hash === "#downloaders") ref.current?.scrollIntoView({ block: "start" });
  }, [loaded, location.hash, location.key]);

  async function act(what, fn) {
    setBusy(what);
    setMsg(null);
    try {
      const r = await fn();
      if (r?.ok === false) setMsg({ ok: false, text: r.error || "Failed." });
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    } finally {
      setBusy(null);
      reload();
    }
  }

  return (
    <div className="card" id="downloaders" ref={ref}>
      <div className="card-title">Tools</div>
      <p className="page-lede">
        Each tool is looked up on your PATH; open one to set its path, sign in, test or update it
        (output also on <Link to="/jobs" className="text-link">Jobs</Link>).
      </p>
      <div className="settings-actions">
        <label className="dl-toggle" title="Asks pypi.org at most once a day per tool; nothing else is sent">
          <input type="checkbox" checked={!!data?.check_updates} disabled={!data || !!busy}
                 onChange={e => act("updates", () => saveSettings({ check_updates: e.target.checked }))} />
          <span>Check PyPI for new versions <span className="dim">(once a day)</span></span>
        </label>
        <div className="page-head-spacer" />
        {data?.checked_at && <span className="dim" title={fmtFullDate(data.checked_at)}>checked {fmtAgo(data.checked_at)}</span>}
        <button type="button" className="btn-secondary" onClick={() => act("check", checkDownloaders)} disabled={!!busy}>
          <Icon name="refresh" size={13} className={busy ? "spin" : ""} />{busy === "check" ? "Checking…" : "Check again"}
        </button>
      </div>
      {msg && <div className="msg err" role="alert">{msg.text}</div>}
      {!data && <div className="dim">{error ? `Could not check the tools: ${error.message}` : "Checking the tools…"}</div>}
      <ul className="dl-list">
        {(data?.tools || []).map(t => (
          <DownloaderRow key={`${t.tool}:${saved[t.tool] || ""}`} info={t} saved={saved[t.tool]} onDirty={onDirty}
                         test={tests[t.tool]} update={updates[t.tool]} shownLog={shownLog} showLog={setShownLog}
                         sites={logins[t.tool]?.sites} login={logins[t.tool]?.login}
                         onSaved={() => { onSaved(); reload(); }}>
            {logins[t.tool]?.form}
          </DownloaderRow>
        ))}
      </ul>
    </div>
  );
}

/* Settings → Tools: the one page FeedVault fetches itself, off by
   default (backend/biofetch.py, docs/API.md "Link-in-bio import"). */
function BioImportCard({ on, onSaved }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const ref = useRef(null);
  const location = useLocation();
  useEffect(() => {
    if (location.hash === "#bio-import") ref.current?.scrollIntoView({ block: "start" });
  }, [location.hash, location.key]);

  async function set(value) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await saveSettings({ bio_import: value });
      if (r?.ok === false) setMsg(r.error || "Save failed.");
      else onSaved();
    } catch (e) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" id="bio-import" ref={ref}>
      <div className="card-title">Link-in-bio import</div>
      <p className="page-lede">
        On a person&rsquo;s page, FeedVault fetches their link-in-bio page (Linktree and the like) once per click and
        adds the accounts and links it lists; nothing else is fetched.
      </p>
      <label className="dl-toggle">
        <input type="checkbox" checked={on} disabled={busy} onChange={e => set(e.target.checked)} />
        <span>Import accounts from a link-in-bio page</span>
      </label>
      {msg && <div className="msg err" role="alert">{msg}</div>}
    </div>
  );
}

/* Settings → Tools → Open links in (docs/API.md "Opening a link
   elsewhere"): where a click on a saved link opens it. This browser (a
   plain link, as always), or a browser FeedVault starts on it, one of its
   profiles, a private window. Only the installed browsers are offered
   (GET /api/open/browsers); a saved one that is gone since stays shown,
   marked, and opening a link then says so. Saved at once, like the
   switches around it; the link rows follow at once (setOpenDefault). */
function OpenLinksCard({ saved, onSaved }) {
  const { browsers } = useOpenLinks();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const ref = useRef(null);
  const location = useLocation();
  useEffect(() => {
    if (location.hash === "#open-links") ref.current?.scrollIntoView({ block: "start" });
  }, [location.hash, location.key]);

  // What the fields show: the choice as sent, at once, back to the saved
  // one when the save fails, and the saved one again once it is read back
  // (not a remount: focus stays in the select).
  const [cur, setCur] = useState(saved);
  const [was, setWas] = useState(saved);
  if (JSON.stringify(was) !== JSON.stringify(saved)) { setWas(saved); setCur(saved); }
  const browser = cur?.browser || "";
  const listed = browsers?.find(b => b.id === browser);
  const profiles = listed?.profiles || [];
  const profile = cur?.profile || "";

  async function set(next) {
    const value = next.browser ? { browser: next.browser, profile: next.profile || null, private: !!next.private } : null;
    setCur(value);
    setBusy(true);
    setMsg(null);
    try {
      const r = await saveSettings({ open_links: value });
      if (r?.ok === false) { setCur(saved); setMsg(r.error || "Save failed."); }
      else { setOpenDefault(r?.config?.open_links ?? value); onSaved(); }
    } catch (e) {
      setCur(saved);
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" id="open-links" ref={ref}>
      <div className="card-title">Open links in</div>
      <p className="page-lede">
        Where a click on a saved link opens it (on Links, a person&rsquo;s page and in search). This browser opens a
        new tab here. Another browser, one of its profiles, or a private window: FeedVault starts that browser on
        the link. Ctrl-click or a middle click still opens a tab here, and each link&rsquo;s Open in&hellip; button
        opens it elsewhere once.
      </p>
      <div className="open-links-row">
        <label className="filter">
          <span>Browser</span>
          <select className="sort-select" aria-label="Browser" value={browser} disabled={busy || !browsers}
                  onChange={e => set({ browser: e.target.value, profile: "", private: cur?.private })}>
            <option value="">This browser (a new tab here)</option>
            {(browsers || []).map(b => <option key={b.id} value={b.id}>{b.name}{b.flatpak ? " (Flatpak)" : ""}</option>)}
            {browser && browsers && !listed && <option value={browser}>{browser} · not found</option>}
          </select>
        </label>
        {browser && (
          <>
            <label className="filter">
              <span>Profile</span>
              <select className="sort-select" aria-label="Profile" value={profile} disabled={busy}
                      onChange={e => set({ browser, profile: e.target.value, private: cur?.private })}>
                <option value="">The browser picks</option>
                {profiles.map(n => <option key={n} value={n}>{n}</option>)}
                {profile && browsers && !profiles.includes(profile) && <option value={profile}>{profile} · not found</option>}
              </select>
            </label>
            <label className="dl-toggle">
              <input type="checkbox" checked={!!cur?.private} disabled={busy}
                     onChange={e => set({ browser, profile, private: e.target.checked })} />
              <span>Private window</span>
            </label>
          </>
        )}
      </div>
      {browsers && browsers.length === 0 && (
        <p className="dim open-links-none">
          No other browser was found (Firefox, Google Chrome, Chromium, Brave or Microsoft Edge, on PATH or as a
          Flatpak).{" "}
          <button type="button" className="btn-ghost" onClick={reloadOpenLinks}>Check again</button>
        </p>
      )}
      {msg && <div className="msg err" role="alert">{msg}</div>}
    </div>
  );
}

/* Settings → Sync → Profile only (#218): the platforms whose sources are
   shown as theirs and never downloaded, unless a source's own Download
   says always. One switch per platform FeedVault knows (routed, or of a
   source), and a field for another (a site no downloader takes yet).
   Saved at once, like the switches above. */
const PLATFORM_NAME = /^[a-z0-9][a-z0-9_.-]{0,63}$/;

function ProfileOnlyCard({ listed, platforms, onSaved }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const [extra, setExtra] = useState("");
  const ref = useRef(null);
  const location = useLocation();
  useEffect(() => {
    if (location.hash === "#profile-only") ref.current?.scrollIntoView({ block: "start" });
  }, [location.hash, location.key]);
  const on = new Set(listed);
  const all = [...new Set([...platforms, ...listed])].sort();
  const typed = extra.trim().toLowerCase();

  async function save(next) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await saveProfileOnlyPlatforms([...next].sort());
      if (r?.ok === false) setMsg(r.error || "Save failed.");
      else { setExtra(""); onSaved(); }
    } catch (e) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  const flip = (platform, value) => {
    const next = new Set(on);
    if (value) next.add(platform); else next.delete(platform);
    save(next);
  };

  return (
    <div className="card" id="profile-only" ref={ref}>
      <div className="card-title">Profile only</div>
      <p className="page-lede">
        A source on a platform ticked here is shown as theirs (on their page, with their accounts) and never
        downloaded: no sync, scheduled or not, no folder. One source can differ: the select on its row
        says Profile only, or a preset to download it anyway. Already downloaded posts stay.
      </p>
      <div className="profile-only-list">
        {all.map(platform => (
          <label key={platform} className="dl-toggle">
            <input type="checkbox" checked={on.has(platform)} disabled={busy} onChange={e => flip(platform, e.target.checked)} />
            <PlatformIcon platform={platform} />
            <span>{platformLabel(platform)}</span>
          </label>
        ))}
      </div>
      <form className="profile-only-add" onSubmit={e => { e.preventDefault(); if (PLATFORM_NAME.test(typed)) flip(typed, true); }}>
        <input type="text" className="page-filter" aria-label="Another platform" placeholder="Another: twitch…"
               value={extra} maxLength={64} disabled={busy} onChange={e => setExtra(e.target.value)} />
        <button type="submit" className="btn-secondary" disabled={busy || !PLATFORM_NAME.test(typed) || on.has(typed)}>
          <Icon name="plus" size={13} />Add
        </button>
      </form>
      {msg && <div className="msg err" role="alert">{msg}</div>}
    </div>
  );
}

/* Settings → Sync: the switch that pauses every source's schedule (a sync
   already queued goes on; Sync still works). */
function SchedulesCard({ paused, onSaved }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  async function set(value) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await saveSettings({ schedules_paused: value });
      if (r?.ok === false) setMsg(r.error || "Save failed.");
      else onSaved();
    } catch (e) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">Schedules</div>
      <p className="page-lede">
        A source can sync hourly, daily or weekly, as its preset says. One that failed waits longer each time, up to a day.
      </p>
      <label className="dl-toggle">
        <input type="checkbox" checked={paused} disabled={busy} onChange={e => set(e.target.checked)} />
        <span>Pause all schedules <span className="dim">(syncs already queued go on; Sync still works)</span></span>
      </label>
      {msg && <div className="msg err" role="alert">{msg}</div>}
    </div>
  );
}

/* Settings → Sync: desktop notifications, off by default. The browser is
   asked for permission only here, when the switch is turned on. With no
   tab showing them, FeedVault uses notify-send when it is installed. */
function DesktopCard({ on, onSaved }) {
  const { started } = useJobs();               // the poll learns the setting now
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const supported = typeof Notification !== "undefined";
  const [permission, setPermission] = useState(supported ? Notification.permission : "unsupported");

  async function set(value) {
    setBusy(true);
    setMsg(null);
    try {
      if (value && supported && Notification.permission === "default") {
        setPermission(await Notification.requestPermission());
      }
      const r = await saveSettings({ desktop_notifications: value });
      if (r?.ok === false) setMsg(r.error || "Save failed.");
      else { onSaved(); started(); }
    } catch (e) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">Desktop notifications</div>
      <p className="page-lede">
        A sync that brings new posts or fails pops up on your desktop: from an open FeedVault tab, or from
        notify-send with none open.
      </p>
      <label className="dl-toggle">
        <input type="checkbox" checked={on} disabled={busy} onChange={e => set(e.target.checked)} />
        <span>Show desktop notifications</span>
      </label>
      {on && permission === "denied" && (
        <div className="msg err" role="status">This browser blocked them for FeedVault: allow them in its site settings. notify-send still works with no tab open.</div>
      )}
      {on && permission === "unsupported" && (
        <div className="dim">This browser has no desktop notifications: notify-send shows them with no tab open.</div>
      )}
      {msg && <div className="msg err" role="alert">{msg}</div>}
    </div>
  );
}

/* How instaloader reaches Instagram when FeedVault syncs a source. FeedVault
   only passes a browser's name, a browser profile's folder or a user name on;
   instaloader does the rest. */
function InstaloaderCard({ saved, onSaved, onDirty }) {
  const [mode,    setMode]    = useState(saved.session?.mode || "none");
  const [browser, setBrowser] = useState(saved.session?.browser || "firefox");
  const [profile, setProfile] = useState(saved.session?.profile || "");
  const [user,    setUser]    = useState(saved.session?.user || "");
  const [pause,   setPause]   = useState(String(saved.pause ?? 60));
  const [saving,  setSaving]  = useState(false);
  const [msg,     setMsg]     = useState(null);

  const session = mode === "cookies" ? cookiesSession(browser, profile)
    : mode === "login" ? { mode, user: user.trim() } : { mode };
  const dirty = JSON.stringify(session) !== JSON.stringify(saved.session || { mode: "none" })
    || pause.trim() !== String(saved.pause ?? 60);
  useReportDirty(onDirty, "Instagram sync", dirty);

  async function save(e) {
    e.preventDefault();
    const seconds = Number(pause);
    if (!/^\d+$/.test(pause.trim()) || seconds > 3600) {
      setMsg({ ok: false, text: "The pause is whole seconds, from 0 to 3600." });
      return;
    }
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveInstaloaderSettings({ session, pause: seconds });
      if (r?.ok) { onSaved(); setMsg({ ok: true, text: "Saved. The next sync uses it." }); }
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">Instagram sync (instaloader)</div>
      <p className="page-lede">
        How instaloader signs in when you click Sync on a source. FeedVault only passes on the browser's
        name, the folder of the browser profile you pick, or your user name: it never sees, reads or stores
        your cookies, password or session file.
      </p>
      <form className="insta-form" onSubmit={save}>
        <fieldset className="insta-modes">
          <legend className="insta-legend">Session</legend>
          <label className="insta-mode">
            <input type="radio" name="insta-mode" value="none" checked={mode === "none"} onChange={() => setMode("none")} />
            <span>
              <span><b>No login</b> (default)</span>
              <span className="creator-sub">Public profiles only. Instagram limits anonymous requests sooner, so expect &ldquo;rate limited&rdquo; on big runs.</span>
            </span>
          </label>
          <label className="insta-mode">
            <input type="radio" name="insta-mode" value="cookies" checked={mode === "cookies"} onChange={() => setMode("cookies")} />
            <span>
              <b>Use my browser&rsquo;s Instagram login</b>
              <span className="creator-sub">instaloader reads the cookies of the browser where you are logged in to Instagram (<code>--load-cookies</code>). Close that browser first if it fails.</span>
            </span>
          </label>
          {mode === "cookies" && (
            <BrowserPick browser={browser} profile={profile}
                         onChange={p => { setBrowser(p.browser); setProfile(p.profile); }} />
          )}
          <label className="insta-mode">
            <input type="radio" name="insta-mode" value="login" checked={mode === "login"} onChange={() => setMode("login")} />
            <span>
              <b>Use a saved instaloader session</b>
              <span className="creator-sub">Run <code>instaloader --login your_name</code> once in a terminal; instaloader keeps its own session file and syncs reuse it (<code>--login</code>). FeedVault never asks for a password: without that file, syncs fail with &ldquo;login needed&rdquo;.</span>
            </span>
          </label>
          {mode === "login" && (
            <input type="text" className="insta-input" placeholder="your Instagram user name" aria-label="Instagram user name"
                   maxLength={30} value={user} onChange={e => setUser(e.target.value)} />
          )}
        </fieldset>
        <label className="insta-pause">
          <span>Pause between two syncs</span>
          <input type="text" inputMode="numeric" className="insta-input" aria-label="Pause in seconds" value={pause}
                 onChange={e => { setPause(e.target.value); setMsg(null); }} />
          <span className="dim">seconds, so Instagram does not see profiles fetched back to back</span>
        </label>
        <div>
          <button type="submit" className="btn-primary" disabled={saving || !dirty || (mode === "login" && !user.trim())}>
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
        {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="alert">{msg.text}</div>}
      </form>
    </div>
  );
}

/* Each tool's metadata mode (docs/API.md "Metadata files"): [mode, label,
   what it does, and with none what is lost]. */
const METADATA_MODES = {
  instaloader: [
    ["full", "Full", "Instagram's whole answer beside each post, compressed (.json.xz)."],
    ["slim", "Slim", "The same, slimmed to what FeedVault reads (a few hundred bytes) as each sync or save ends."],
    ["none", "None", "Media only, named with the date and shortcode (no .json.xz, no caption .txt). Lost: captions, "
      + "hashtags, counts, location, the numeric account id (the folder is the account), stories show as posts."],
  ],
  "gallery-dl": [
    ["full", "Full", "A JSON beside each file."],
    ["none", "None", "Files only, named with the site, post id, number and date. Lost: captions, hashtags, counts, "
      + "retweet and quote notes, profile bios for suggestions; the folder is the account, and trashing a post adds "
      + "no gallery-dl archive entry (its sync already did)."],
  ],
  "yt-dlp": [
    ["full", "Full", "An info JSON and a thumbnail beside each video."],
    ["none", "None", "The video alone: title, date, description, link, chapters and thumbnail embedded in it "
      + "(webm becomes mkv), read back with ffprobe when there is one. Lost: counts, hashtags beyond the text, "
      + "the YouTube length check when indexing (the sync still skips long videos)."],
  ],
};

/* Settings → Sync: each tool's metadata files, and instaloader's slimmed
   (slim.py). New ones arrive compressed and whole; slim slims them as
   each sync or save ends. The button slims the ones already on disk: a
   first job counts them and changes nothing, the dialog says what goes
   for good, a second job does it. Both are read from the shared jobs
   poll, so they survive leaving the page. ``current``: {tool: mode}. */
/* ``ffmpeg``: whether FeedVault finds one: yt-dlp's none embeds with it. */
function MetadataCard({ current, ffmpeg = true, onSaved }) {
  const { list, started } = useJobs();
  const [busy,   setBusy]   = useState(false);
  const [msg,    setMsg]    = useState(null);
  const [asked,  setAsked]  = useState(null);   // the count this page started: its answer opens the dialog
  const [dlgErr, setDlgErr] = useState(null);
  const { preview, apply } = slimJobs(list?.jobs);
  const answer = asked != null && preview?.id === asked && ENDED.has(preview.state) ? preview : null;
  const counting = asked != null && !answer;
  const working = !!apply && !ENDED.has(apply.state);
  // The count's answer: files to slim (the dialog), or a line saying why there is nothing to confirm.
  const counted = answer?.state === "done" && answer.result && !answer.result.stopped ? answer.result : null;
  const found = counted?.files ? counted : null;
  const unread = counted?.failures ? ` ${plural(counted.failures, "file")} could not be read: see the job's log.` : "";
  const answered = !answer || found ? null
    : !counted ? { ok: false, text: `Not counted: ${answer.message || answer.state}.` }
    : { ok: !counted.failures, text: `Nothing to slim: ${plural(counted.checked, "instaloader metadata file")} checked, ${counted.checked === 1 ? "it is" : "all"} slim and compressed already.${unread}` };

  async function set(tool, mode) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await saveSettings({ [tool]: { metadata: mode } });
      if (r?.ok === false) setMsg({ ok: false, text: r.error || "Save failed." });
      else onSaved();
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    } finally {
      setBusy(false);
    }
  }

  async function count() {
    setMsg(null);
    try {
      const r = await startJob(SLIM_KIND, { mode: "preview" });
      if (r?.ok) { started(r.job); setDlgErr(null); setAsked(r.job.id); }
      else setMsg({ ok: false, text: r?.error || "Could not start it." });
    } catch (e) {
      setMsg({ ok: false, text: e.message });
    }
  }

  async function run() {
    setBusy(true);
    setDlgErr(null);
    try {
      const r = await startJob(SLIM_KIND, { mode: "apply" });
      if (!r?.ok) { setDlgErr(r?.error || "Could not start it."); return; }
      started(r.job);
      setAsked(null);
    } catch (e) {
      setDlgErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  const failed = apply && ENDED.has(apply.state) ? apply.result?.failed || [] : [];
  const more = (apply?.result?.failures ?? 0) - failed.length;
  return (
    <div className="card" id="slim-metadata">
      <div className="card-title">Metadata files</div>
      <p className="page-lede">
        What each tool writes beside the media it downloads, unless a preset or a profile&rsquo;s custom options choose
        otherwise (<a href="#presets" className="text-link">Presets</a>). It changes new
        downloads only: the files already there stay as they are.
      </p>
      <div className="metadata-modes">
        {Object.entries(METADATA_MODES).map(([tool, modes]) => (
          <fieldset key={tool} className="metadata-tool">
            <legend>{tool}</legend>
            {modes.map(([m, label, effect]) => (
              <label key={m} className="insta-mode">
                <input type="radio" name={`${tool}-metadata`} checked={(current[tool] || "full") === m} disabled={busy}
                       onChange={() => set(tool, m)} />
                <span>
                  <b>{label}</b>
                  <span className="creator-sub">{effect}</span>
                </span>
              </label>
            ))}
            {tool === "yt-dlp" && current[tool] === "none" && !ffmpeg && <NoFfmpeg />}
          </fieldset>
        ))}
      </div>
      <div className="slim-existing">
        <p className="page-lede">
          instaloader&rsquo;s metadata files already in your media roots stay as they are until you slim them here.
          This counts them first, and changes nothing until you confirm.
        </p>
        <div className="settings-actions">
          <button type="button" className="btn-secondary" onClick={count} disabled={counting || working}>
            <Icon name="search" size={14} />{counting ? "Counting…" : "Slim existing metadata…"}
          </button>
          <JobStatus job={apply} what="Slimming" />
        </div>
        {failed.length > 0 && (
          <ul className="slim-failed">
            {failed.map(f => <li key={f.path}><code>{f.path}</code> <span className="dim">{f.error}</span></li>)}
            {more > 0 && <li className="dim">and {plural(more, "other")}: see the job&rsquo;s log on the <Link to="/jobs" className="text-link">Jobs</Link> page</li>}
          </ul>
        )}
      </div>
      {(msg || answered) && <div className={`msg ${(msg || answered).ok ? "ok" : "err"}`} role="status">{(msg || answered).text}</div>}
      <ConfirmDialog
        open={!!found}
        danger
        busy={busy}
        error={dlgErr}
        title={`Slim ${plural(found?.files ?? 0, "metadata file")}?`}
        confirmLabel={`Slim ${plural(found?.files ?? 0, "file")}`}
        onConfirm={run}
        onCancel={() => setAsked(null)}
      >
        <p>
          {plural(found?.files ?? 0, "instaloader metadata file")} under your media roots
          take{found?.files === 1 ? "s" : ""} <strong>{fmtBytes(found?.bytes_before ?? 0)}</strong> now and would
          take <strong>{fmtBytes(found?.bytes_after ?? 0)}</strong>. That is measured, not estimated: each was slimmed
          and compressed in memory to count it.
          {found?.clean ? ` ${plural(found.clean, "other")} ${found.clean === 1 ? "is" : "are"} slim already.` : ""}
          {found?.failures ? ` ${plural(found.failures, "file")} could not be read and will be left as ${found.failures === 1 ? "it is" : "they are"}.` : ""}
        </p>
        <p>
          Each is rewritten compressed, holding only what FeedVault reads: the post&rsquo;s id, date, author, caption,
          counts and location, or a profile&rsquo;s bio and links. The rest of what Instagram sent is removed: picture
          and video addresses, a carousel&rsquo;s items, tagged accounts, comment previews, the iPhone copy of it all.
        </p>
        <p>
          <strong>This cannot be undone.</strong> For a post that is gone from Instagram, what is removed cannot be
          fetched again. Pictures, videos, captions and comments files are not touched.
        </p>
      </ConfirmDialog>
    </div>
  );
}

/* "used by 12 profiles", or "no profile" */
const usedBy = n => (n ? `used by ${plural(n, "profile")}` : "no profile");

/* One preset's form, in a wide sheet (components/SettingsForm.jsx): its
   name (Default's is fixed), how many profiles follow it, the options form
   with what differs from Default marked, then Save and Cancel pinned at the
   bottom and, for a named one, Delete (asked first: the profiles that
   follow it go back to Default). ``preset``: "default", a named preset, or
   null for a new one, which starts as a copy of Default. */
function PresetEditor({ block, preset, config, onClose, onSaved }) {
  const { tool, platform, choices } = block;
  const isDefault = preset === "default";
  const named = preset && !isDefault ? preset : null;
  const where = `${platformLabel(platform)} (${tool})`;
  const [base] = useState(() => formOf(block.defaults, choices));
  const [saved] = useState(() => formOf(named ? named.options : block.defaults, choices));
  const [form, setForm] = useState(saved);
  const [name, setName] = useState(named?.name || "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [dlgErr, setDlgErr] = useState(null);
  const toast = useToast();
  const dirty = !sameOptions(form, saved, choices) || name.trim() !== (named?.name || "");
  const problem = formError(form, choices);
  const session = (config[tool] || {}).session;
  const unnamed = !isDefault && !name.trim();
  const followers = isDefault ? block.default_sources : named?.sources || 0;

  async function save() {
    setBusy(true);
    setMsg(null);
    try {
      const options = optionsOf(form, choices);
      const r = isDefault ? await saveSourceDefaults(tool, platform, options)
        : named ? await updatePreset(named.id, { name: name.trim(), options })
          : await createPreset({ tool, platform, name: name.trim(), options });
      if (!r?.ok) { setMsg(r?.error || "Save failed."); return; }
      toast(`${isDefault ? "Default" : name.trim()}: preset saved for ${where}.`);
      refreshPresets();
      onClose();
      onSaved();
    } catch (err) {
      setMsg(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    setDlgErr(null);
    try {
      const r = await deletePreset(named.id);
      if (!r?.ok) { setDlgErr(r?.error || "Could not delete it."); return; }
      toast(`Preset ${named.name} deleted${r.sources ? `: ${plural(r.sources, "profile")} back on Default` : ""}.`);
      refreshPresets();
      onClose();
      onSaved();
    } catch (err) {
      setDlgErr(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <OptionsSheet
      className="preset-editor"
      title={isDefault ? `Default preset · ${where}` : named ? `Preset ${named.name} · ${where}` : `New preset · ${where}`}
      subtitle={
        <span>
          {isDefault ? "New profiles start on it. " : named ? "" : "Starts as a copy of Default. "}
          {named || isDefault ? `${cap(usedBy(followers))}: a change reaches ${followers === 1 ? "it" : "them"} from the next sync.`
            : "Pick it on a profile's row once it is saved."}
        </span>
      }
      dirty={dirty}
      busy={busy}
      error={msg || problem || (unnamed && dirty ? "Give it a name." : null)}
      saveDisabled={unnamed || !!problem || (!!preset && !dirty)}
      onSave={save}
      onClose={onClose}
      discardText={`The changes to ${isDefault ? "Default" : named?.name || "the new preset"} (${where}) are not saved.`}
      footerStart={named && (
        <button type="button" className="btn-danger-soft" disabled={busy} onClick={() => { setDlgErr(null); setDeleting(true); }}>
          <Icon name="trash" size={13} />Delete…
        </button>
      )}
    >
      <section className="setting-section preset-name-card">
        <div className="setting-rows">
          <div className="setting-row">
            <div className="setting-row-text">
              <span className="setting-row-labelline"><span className="setting-row-label">Name</span></span>
              <span className="setting-row-help">
                {isDefault ? "Default's name is fixed: every platform has one." : "Short and plain: what a profile on it gets, e.g. “Images only”, “Weekly”."}
              </span>
            </div>
            <div className="setting-row-control">
              {isDefault ? <b>Default</b> : (
                <input type="text" className="page-filter preset-name-input" aria-label="Preset name" maxLength={PRESET_NAME_MAX} value={name}
                       placeholder="Images only, Weekly…" autoFocus={!named} onChange={e => { setName(e.target.value); setMsg(null); }} />
              )}
            </div>
          </div>
        </div>
      </section>
      <SourceOptions tool={tool} platform={platform} target={null} choices={choices} session={session} form={form}
                     onChange={f => { setForm(f); setMsg(null); }} metadata={{ setting: config[tool]?.metadata, ffmpeg: config.ffmpeg }}
                     base={isDefault ? null : base} baseLabel="Default" />
      <ConfirmDialog open={deleting} danger busy={busy} error={dlgErr} title={`Delete the preset ${named?.name}?`}
                     confirmLabel="Delete preset" onConfirm={remove} onCancel={() => setDeleting(false)}>
        {named?.sources ? `${plural(named.sources, "profile")} of ${where} follow${named.sources === 1 ? "s" : ""} it: `
          + `${named.sources === 1 ? "it goes" : "they go"} back to Default.` : "No profile follows it."}
      </ConfirmDialog>
    </OptionsSheet>
  );
}

const cap = s => s[0].toUpperCase() + s.slice(1);

/* The profiles on one preset (``from``: { value: "default" | an id |
   "custom", name }) moved to another, ticked ones only: each is saved as
   picking the preset on its row would (a Custom one's own options go). One
   whose sync is queued or running is refused by the backend: counted and
   left. */
function MoveProfilesDialog({ block, from, onClose, onMoved }) {
  const toast = useToast();
  const { data, error: loadError } = useApi(getSources);
  const list = data ? presetFollowers(data.sources, block, from.value) : null;
  const targets = [{ id: "", name: "Default" }, ...block.presets].filter(p => (p.id || "default") !== from.value);
  const [to, setTo] = useState(targets[0]?.id ?? "");
  const [skipped, setSkipped] = useState(() => new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const where = `${platformLabel(block.platform)} (${block.tool})`;
  const chosen = (list || []).filter(s => !skipped.has(s.id));
  const toName = targets.find(p => p.id === to)?.name || "Default";

  async function move() {
    setBusy(true);
    setError(null);
    let moved = 0;
    const failed = [];
    try {
      for (const s of chosen) {
        const r = await updateSource(s.id, { preset: to || null });
        if (r?.ok) moved += 1;
        else failed.push(`${sourceName(s)}: ${r?.error || "not moved"}`);
      }
    } catch (err) {
      failed.push(err.message);
    } finally {
      setBusy(false);
    }
    if (moved) {
      toast(`${plural(moved, "profile")} moved to ${toName}.`);
      refreshPresets();
      onMoved();
    }
    if (failed.length) setError(`${failed.length} not moved: ${failed.slice(0, 3).join("; ")}${failed.length > 3 ? "…" : ""}`);
    else onClose();
  }

  return (
    <ConfirmDialog open title={`Move the profiles on ${from.name} · ${where}`} busy={busy} error={error || loadError?.message}
                   confirmLabel={chosen.length === 1 ? `Move 1 profile to ${toName}` : `Move ${chosen.length} profiles to ${toName}`}
                   confirmDisabled={!list || !chosen.length || !targets.length} onConfirm={move} onCancel={onClose}>
      <p>
        {from.value === "custom" ? "These profiles have options of their own: moved, they follow the preset and their own options go."
          : "They follow the preset picked here from their next sync."}
      </p>
      <label className="move-to">
        <span className="preset-name-label">Move to</span>
        <select className="sort-select" aria-label="Preset to move them to" value={to} onChange={e => setTo(e.target.value)}>
          {targets.map(p => <option key={p.id || "default"} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      {!list ? <div className="dim">Loading the profiles…</div> : !list.length ? <div className="dim">No profile follows it.</div> : (
        <div className="move-list" role="group" aria-label="Profiles to move">
          <label className="move-item move-all">
            <input type="checkbox" checked={!skipped.size} ref={el => { if (el) el.indeterminate = skipped.size > 0 && skipped.size < list.length; }}
                   onChange={() => setSkipped(skipped.size ? new Set() : new Set(list.map(s => s.id)))} />
            <b>All {list.length}</b>
          </label>
          {list.map(s => (
            <label key={s.id} className="move-item">
              <input type="checkbox" checked={!skipped.has(s.id)}
                     onChange={() => setSkipped(k => { const n = new Set(k); if (n.has(s.id)) n.delete(s.id); else n.add(s.id); return n; })} />
              <span className="move-name" title={sourceName(s)}>{sourceName(s)}</span>
              {s.person && <span className="dim move-person">{s.person.name}</span>}
            </label>
          ))}
        </div>
      )}
    </ConfirmDialog>
  );
}

/* One platform's presets: Default, then the named ones, each a row with
   what it downloads, how many profiles use it, Move… (its profiles to
   another preset) and Edit; the Custom profiles, which follow none; New
   preset; and, while there is only Default, the nudge to make some. */
function PresetGroup({ block, config, edit, onSaved }) {
  const { tool, platform } = block;
  const key = `${tool}:${platform}`;
  const where = `${platformLabel(platform)} (${tool})`;
  const [moving, setMoving] = useState(null);
  const rows = [{ id: "default", name: "Default", options: block.defaults, sources: block.default_sources, preset: "default" },
                ...block.presets.map(p => ({ ...p, preset: p }))];
  const full = block.presets.length >= PRESETS_MAX;
  const open = edit.editing?.startsWith(`${key}:`) ? edit.editing.slice(key.length + 1) : null;
  const editing = open === "new" ? null : open === "default" ? "default" : block.presets.find(p => p.id === open);
  const move = (value, name, count) => count > 0 && (
    <button type="button" className="btn-link preset-move" aria-label={`Move the profiles on ${name}, ${where}`}
            title={`Move some or all of them to another preset`} onClick={() => setMoving({ value, name })}>Move…</button>
  );
  return (
    <section className="preset-group" data-presets={key} aria-label={`Presets of ${where}`}>
      <div className="preset-group-head">
        <PlatformIcon platform={platform} />
        <b>{platformLabel(platform)}</b>
        <ToolBadge tool={tool} />
        <span className="dim preset-group-count">
          {plural(block.sources, "profile")}{block.custom > 0 && ` · ${block.custom} custom`}
        </span>
      </div>
      <ul className="preset-list">
        {rows.map(r => {
          const line = presetLine(block, r.options);
          return (
            <li key={r.id} className="preset-row" data-preset={r.id}>
              <span className="preset-row-head">
                <b className="preset-name" title={r.name}>{r.name}</b>
                {r.id === "default" && <span className="chip preset-default-chip" title="New profiles start on it">new profiles</span>}
                <span className="dim preset-summary" title={line}>{line}</span>
                <span className={`preset-count${r.sources ? "" : " dim"}`}>{usedBy(r.sources)}</span>
                <span className="preset-row-actions">
                  {move(r.id, r.name, r.sources)}
                  <button type="button" className="btn-link" aria-label={`Edit ${r.name}, ${where}`}
                          onClick={() => edit.open(`${key}:${r.id}`)}>Edit</button>
                </span>
              </span>
            </li>
          );
        })}
        {/* The profiles with settings of their own follow no preset: the
            count adds up; the row opens them in Creators → Sources (#268),
            and Move… puts them on a preset. */}
        {block.custom > 0 && (
          <li className="preset-row is-custom" data-preset="custom">
            <span className="preset-row-head">
              <Link to={`/creators?${new URLSearchParams({ sources: "custom", platform, tool })}`} className="preset-custom-link"
                    title={`The ${platformLabel(platform)} profiles with settings of their own, in Creators → Sources`}>
                <b className="preset-name">Custom</b>
                <Icon name="chevRight" size={14} className="preset-custom-chev" />
              </Link>
              <span className="dim preset-summary" title="their own options, no preset: move them onto one">their own options, no preset: move them onto one</span>
              <span className="preset-count">{usedBy(block.custom)}</span>
              <span className="preset-row-actions">{move("custom", "Custom", block.custom)}</span>
            </span>
          </li>
        )}
      </ul>
      {block.presets.length === 0 && <StarterPrompt block={block} onCreated={onSaved} />}
      <button type="button" className="btn-link preset-new" disabled={full} aria-label={`New preset, ${where}`}
              title={full ? `${PRESETS_MAX} presets at most per platform` : `Starts as a copy of Default`}
              onClick={() => edit.open(`${key}:new`)}>
        <Icon name="plus" size={12} />New preset
      </button>
      {open && (
        <PresetEditor key={open} block={block} preset={editing ?? null} config={config} onClose={() => edit.open(null)} onSaved={onSaved} />
      )}
      {moving && <MoveProfilesDialog block={block} from={moving} onClose={() => setMoving(null)} onMoved={onSaved} />}
    </section>
  );
}

/* Settings → Sync: the presets a profile can follow, per platform and
   tool (docs/API.md "Presets"). Each has a Default, which new profiles
   start on (added one by one, from a person, a suggestion or the
   userscript), and the named ones made here; a profile picks one on its
   row. One opens for editing at a time, in a sheet. The platforms nobody
   uses yet (no profile, no preset, a built-in Default) wait behind "Show
   unused" (#237). */
function PresetsCard({ blocks, config, onSaved }) {
  const ref = useRef(null);
  const location = useLocation();
  const [editing, setEditing] = useState(null);
  const edit = { editing, open: setEditing };
  const [unused, setUnused] = useState(false);
  useEffect(() => {
    if (location.hash === "#presets" || location.hash === "#download-defaults") ref.current?.scrollIntoView({ block: "start" });
  }, [location.hash, location.key]);
  const used = b => b.sources > 0 || b.presets.length > 0 || b.set.length > 0;
  const rest = blocks.filter(b => !used(b)).length;
  const shown = blocks.filter(b => unused || used(b) || editing?.startsWith(`${b.tool}:${b.platform}:`));
  const bare = shown.filter(b => b.sources > 0 && !b.presets.length).length;
  return (
    <div className="card" id="presets" ref={ref}>
      {/* The card's old name, still linked to. */}
      <span id="download-defaults" />
      <div className="card-title">Presets</div>
      <p className="page-lede">
        The way to set what a profile downloads: make a preset once (&ldquo;Full archive&rdquo;, &ldquo;Images only&rdquo;,
        &ldquo;Weekly&rdquo;…), then pick it on each profile&rsquo;s row. A change reaches every profile on it from its next
        sync. Each platform has a Default, which new profiles start on.
        {bare > 0 && <> <b className="preset-lede-nudge">{bare === 1 ? "1 platform has" : `${bare} platforms have`} only Default.</b></>}
      </p>
      <div className="preset-groups">
        {shown.map(b => (
          <PresetGroup key={`${b.tool}:${b.platform}`} block={b} config={config} edit={edit} onSaved={onSaved} />
        ))}
        {!shown.length && <div className="empty">No profile yet. Show the unused platforms to set their presets first.</div>}
      </div>
      {rest > 0 && (
        <button type="button" className="btn-link preset-unused" aria-expanded={unused} onClick={() => setUnused(!unused)}>
          {unused ? `Hide unused (${rest})` : `Show unused (${rest})`}
        </button>
      )}
    </div>
  );
}

const COOKIE_TOOLS = {
  "gallery-dl": { title: "X, Reddit, Bluesky, pixiv sync (gallery-dl)", short: "X, Reddit, Bluesky, pixiv", sites: "X, Reddit, Bluesky or pixiv" },
  "yt-dlp": { title: "YouTube and TikTok sync (yt-dlp)", short: "YouTube and TikTok", sites: "YouTube or TikTok" },
};
const TOOL_PAUSE = 30;
const IGNORE_FLAG = { "gallery-dl": "--config-ignore", "yt-dlp": "--ignore-config" };
const PAUSE_TEXT = {
  "gallery-dl": "seconds, so X and the others do not see profiles fetched back to back",
  "yt-dlp": "seconds, so TikTok and YouTube do not see profiles fetched back to back",
};

/* How gallery-dl or yt-dlp reaches the sites when FeedVault syncs a source:
   anonymously, or with a browser's cookies, which the tool reads itself; and
   the pause between two of its syncs. yt-dlp's card also has the YouTube
   length limit. */
function CookiesCard({ tool, saved, maxSeconds, onSaved, msg, setMsg, onDirty }) {
  const { title, sites } = COOKIE_TOOLS[tool];
  const [mode,    setMode]    = useState(saved.session?.mode || "none");
  const [browser, setBrowser] = useState(saved.session?.browser || "firefox");
  const [profile, setProfile] = useState(saved.session?.profile || "");
  const [longest, setLongest] = useState(String(maxSeconds ?? 180));
  const [pause,   setPause]   = useState(String(saved.pause ?? TOOL_PAUSE));
  const [ignore,  setIgnore]  = useState(!!saved.ignore_config);
  const [saving,  setSaving]  = useState(false);

  const session = mode === "cookies" ? cookiesSession(browser, profile) : { mode };
  const youtube = tool === "yt-dlp";
  const dirty = JSON.stringify(session) !== JSON.stringify(saved.session || { mode: "none" })
    || pause.trim() !== String(saved.pause ?? TOOL_PAUSE)
    || ignore !== !!saved.ignore_config
    || (youtube && longest.trim() !== String(maxSeconds ?? 180));
  useReportDirty(onDirty, title, dirty);

  async function save(e) {
    e.preventDefault();
    if (!/^\d+$/.test(pause.trim()) || Number(pause) > 3600) {
      setMsg({ ok: false, text: "The pause is whole seconds, from 0 to 3600." });
      return;
    }
    const changes = { [tool]: { session, pause: Number(pause), ignore_config: ignore } };
    if (youtube) {
      const seconds = Number(longest);
      if (!/^\d+$/.test(longest.trim()) || seconds < 1 || seconds > 86400) {
        setMsg({ ok: false, text: "The length is whole seconds, from 1 to 86400." });
        return;
      }
      changes.youtube_max_seconds = seconds;
    }
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveSettings(changes);
      if (r?.ok) { onSaved(); setMsg({ ok: true, text: "Saved. The next sync uses it." }); }
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card">
      <div className="card-title">{title}</div>
      <p className="page-lede">
        How {tool} signs in when you click Sync on a source. FeedVault only passes on the browser&rsquo;s
        name and the folder of the browser profile you pick: it never sees, reads or stores your cookies or
        credentials.
      </p>
      <form className="insta-form" onSubmit={save}>
        <fieldset className="insta-modes">
          <legend className="insta-legend">Session</legend>
          <label className="insta-mode">
            <input type="radio" name={`${tool}-mode`} value="none" checked={mode === "none"} onChange={() => setMode("none")} />
            <span>
              <span><b>No login</b> (default)</span>
              <span className="creator-sub">Public profiles only. Some sites show less, or limit requests sooner, without a login.</span>
            </span>
          </label>
          <label className="insta-mode">
            <input type="radio" name={`${tool}-mode`} value="cookies" checked={mode === "cookies"} onChange={() => setMode("cookies")} />
            <span>
              <b>Use my browser&rsquo;s login</b>
              <span className="creator-sub">
                {tool} reads the cookies of the browser where you are logged in to {sites} (<code>--cookies-from-browser</code>).
                Close that browser first if it fails.
                {youtube && <> yt-dlp copies the cookies it used into each video&rsquo;s <code>.info.json</code>; FeedVault
                  removes them from the files right after each sync.</>}
              </span>
            </span>
          </label>
          {mode === "cookies" && (
            <BrowserPick browser={browser} profile={profile}
                         onChange={p => { setBrowser(p.browser); setProfile(p.profile); }} />
          )}
        </fieldset>
        <label className="insta-pause">
          <span>Pause between two syncs</span>
          <input type="text" inputMode="numeric" className="insta-input" aria-label={`${tool} pause in seconds`} value={pause}
                 onChange={e => { setPause(e.target.value); setMsg(null); }} />
          <span className="dim">{PAUSE_TEXT[tool]}</span>
        </label>
        <label className="insta-mode">
          <input type="checkbox" checked={ignore} onChange={e => { setIgnore(e.target.checked); setMsg(null); }} />
          <span>
            <b>Ignore my {tool} config</b>
            <span className="creator-sub">
              Syncs skip your own {tool} config files (<code>{IGNORE_FLAG[tool]}</code>). A config can change where files
              go or how they are named, turn off the metadata FeedVault reads, or run commands after each download. Off by
              default: logins and cookies kept there are skipped too.
            </span>
          </span>
        </label>
        {youtube && (
          <label className="insta-pause">
            <span>Longest YouTube video</span>
            <input type="text" inputMode="numeric" className="insta-input" aria-label="Longest YouTube video in seconds"
                   value={longest} onChange={e => { setLongest(e.target.value); setMsg(null); }} />
            <span className="dim">seconds; longer ones are not downloaded nor indexed (left to ChannelVault)</span>
          </label>
        )}
        <div>
          <button type="submit" className="btn-primary" disabled={saving || !dirty}>
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
        {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="alert">{msg.text}</div>}
      </form>
      {youtube && <InfoJsonCookies />}
    </div>
  );
}

/* Info JSONs written before FeedVault removed the cookies after each sync:
   counted first (a dry run), then cleaned once confirmed. */
function InfoJsonCookies() {
  const [found,   setFound]   = useState(null);   // the dry run's answer, while the dialog is open
  const [busy,    setBusy]    = useState(false);
  const [dlgErr,  setDlgErr]  = useState(null);
  const [msg,     setMsg]     = useState(null);

  async function check() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await cleanInfoJsonCookies(false);
      if (!r?.ok) setMsg({ ok: false, text: r?.error || "Could not check the info JSONs." });
      else if (!r.files) setMsg({ ok: true, text: `No yt-dlp info JSON holds cookies (${plural(r.checked, "info JSON")} checked).` });
      else { setDlgErr(null); setFound(r); }
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setBusy(false);
    }
  }

  async function run() {
    setBusy(true);
    setDlgErr(null);
    try {
      const r = await cleanInfoJsonCookies(true);
      if (!r?.ok) { setDlgErr(r?.error || "Could not clean the info JSONs."); return; }
      setFound(null);
      const failed = r.failures ? ` ${plural(r.failures, "file")} could not be changed: ${r.failed.map(f => `${f.path} (${f.error})`).join(", ")}${r.failures > r.failed.length ? ", …" : ""}` : "";
      setMsg({ ok: !r.failures, text: `Removed the cookies from ${plural(r.files, "info JSON")}.${failed}` });
    } catch (err) {
      setDlgErr(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="info-cookies">
      <p className="page-lede">
        Videos synced with cookies before FeedVault did this still have them in their <code>.info.json</code>.
        This looks through every yt-dlp info JSON under your media roots and counts those first.
      </p>
      <div className="settings-actions">
        <button type="button" className="btn-secondary" onClick={check} disabled={busy}>
          <Icon name="search" size={14} />{busy && !found ? "Checking…" : "Remove cookies from existing yt-dlp info JSONs…"}
        </button>
      </div>
      {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="status">{msg.text}</div>}
      <ConfirmDialog
        open={!!found}
        busy={busy}
        error={dlgErr}
        title={`Remove the cookies from ${plural(found?.files ?? 0, "info JSON")}?`}
        confirmLabel="Remove cookies"
        onConfirm={run}
        onCancel={() => setFound(null)}
      >
        <p>
          {plural(found?.files ?? 0, "yt-dlp info JSON")} of the {plural(found?.checked ?? 0, "info JSON")} under your
          media roots hold cookies. Each is rewritten without its <code>cookies</code> and <code>Cookie</code> headers;
          everything else in it, and its date, stay the same.
        </p>
      </ConfirmDialog>
    </div>
  );
}

const ROUTE_TOOLS = ["gallery-dl", "yt-dlp", "instaloader"];

/* Which tool syncs a pasted link, by its host: a host matches itself and its
   subdomains, the longest entry wins. instaloader is for instagram.com only. */
function RoutesCard({ saved, onSaved, msg, setMsg, onDirty }) {
  const [rows,   setRows]   = useState(() => Object.entries(saved).map(([host, tool]) => ({ host, tool })));
  const [saving, setSaving] = useState(false);

  const table = Object.fromEntries(rows.filter(r => r.host.trim()).map(r => [r.host.trim().toLowerCase(), r.tool]));
  const dirty = JSON.stringify(table) !== JSON.stringify(saved);
  useReportDirty(onDirty, "Link routing", dirty);

  function edit(i, change) {
    setRows(list => list.map((r, j) => (j === i ? { ...r, ...change } : r)));
    setMsg(null);
  }

  async function save(e) {
    e.preventDefault();
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveSettings({ routes: table });
      if (r?.ok) { onSaved(); setMsg({ ok: true, text: "Saved. New links use it; existing sources keep their tool, but one whose site is no longer listed cannot sync." }); }
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card" id="link-routing">
      <div className="card-title">Link routing</div>
      <p className="page-lede">
        Which downloader a pasted profile link goes to, by its site. A site covers its subdomains too
        (<code>m.youtube.com</code>); a link to a site not listed is refused.
      </p>
      <form className="insta-form" onSubmit={save}>
        <ul className="route-list">
          {rows.map((r, i) => (
            <li key={i} className="route-row">
              <input type="text" className="insta-input route-host" aria-label="Site" placeholder="example.com"
                     maxLength={253} value={r.host} onChange={e => edit(i, { host: e.target.value })} />
              <select className="sort-select insta-input route-tool" aria-label={`Tool for ${r.host || "this site"}`} value={r.tool}
                      onChange={e => edit(i, { tool: e.target.value })}>
                {ROUTE_TOOLS.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
              <button type="button" className="del-btn del-btn-danger" aria-label={`Remove ${r.host}`} title="Remove"
                      onClick={() => { setRows(list => list.filter((_, j) => j !== i)); setMsg(null); }}>
                <Icon name="trash" size={15} />
              </button>
            </li>
          ))}
        </ul>
        <div className="settings-actions">
          <button type="button" className="btn-secondary" onClick={() => setRows(list => [...list, { host: "", tool: "gallery-dl" }])}>
            <Icon name="plus" size={14} />Add a site
          </button>
          <button type="submit" className="btn-primary" disabled={saving || !dirty}>
            {saving ? "Saving…" : "Save"}
          </button>
          {dirty && (
            <button type="button" className="btn-ghost"
                    onClick={() => { setRows(Object.entries(saved).map(([host, tool]) => ({ host, tool }))); setMsg(null); }}>
              Discard changes
            </button>
          )}
        </div>
        {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="alert">{msg.text}</div>}
      </form>
    </div>
  );
}

/* What a saved link with no title is called, by its site (linklabels.py):
   one rule per site, cut as a link's site is (linkSite), so a pasted
   address does. The label is read at each display, never written into the
   links: an edit or a removal changes every link of the site at once. */
function LinkLabelsCard({ saved, onSaved, msg, setMsg, onDirty }) {
  const fromSaved = () => Object.entries(saved).map(([site, label]) => ({ site, label }));
  const [rows,   setRows]   = useState(fromSaved);
  const [saving, setSaving] = useState(false);
  const ref = useRef(null);
  const location = useLocation();
  useEffect(() => {
    if (location.hash === "#link-labels") ref.current?.scrollIntoView({ block: "start" });
  }, [location.hash, location.key]);

  // Each row as it will go (an empty one is left out): its site cut, its label's spaces collapsed.
  const read = rows.map(r => {
    const text = r.label.split(/\s+/).filter(Boolean).join(" ");
    return { ...r, cut: linkSite(r.site), text, empty: !r.site.trim() && !text };
  });
  const filled = read.filter(r => !r.empty);
  const count = {};
  for (const r of filled) if (r.cut) count[r.cut] = (count[r.cut] || 0) + 1;
  // What is wrong with a row, said under it; Save waits until none is, and every row has a label.
  const problem = r => (!r.cut ? "Not a site: type a host such as patreon.com, or paste an address"
    : count[r.cut] > 1 ? `${r.cut} has another rule above or below`
    : r.text.length > MAX_LINK_LABEL ? `At most ${MAX_LINK_LABEL} characters` : null);
  const blocked = filled.some(r => problem(r) || !r.text) || filled.length > MAX_LINK_LABELS;
  const sent = Object.fromEntries(filled.map(r => [r.cut || r.site.trim(), r.text]));
  const dirty = JSON.stringify(filled.map(r => [r.cut || r.site.trim(), r.text])) !== JSON.stringify(Object.entries(saved));
  useReportDirty(onDirty, "Link labels", dirty);

  function edit(i, change) {
    setRows(list => list.map((r, j) => (j === i ? { ...r, ...change } : r)));
    setMsg(null);
  }

  async function save(e) {
    e.preventDefault();
    if (blocked) return;
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveSettings({ link_labels: sent });
      if (r?.ok) { onSaved(); setMsg({ ok: true, text: "Saved. Every link of these sites with no title of its own shows its label." }); }
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="card" id="link-labels" ref={ref}>
      <div className="card-title">Link labels</div>
      <p className="page-lede">
        What a saved link with no title of its own is called, by site and its subdomains: <code>patreon.com</code> → “Patreon”.
      </p>
      <form className="insta-form" onSubmit={save}>
        {rows.length > 0 && (
          <ul className="route-list">
            {rows.map((r, i) => {
              const row = read[i];
              const why = !row.empty && problem(row);
              const cut = row.cut && row.cut !== r.site.trim().toLowerCase() ? row.cut : null;
              return (
                <li key={i} className="link-label-row">
                  <div className="route-row">
                    <input type="text" className="insta-input route-host" aria-label="Site" placeholder="patreon.com"
                           spellCheck={false} autoComplete="off" maxLength={2048} value={r.site}
                           aria-invalid={why && !row.cut ? true : undefined}
                           onChange={e => edit(i, { site: e.target.value })} />
                    <input type="text" className="insta-input link-label-text" placeholder="Patreon"
                           aria-label={`Label for ${row.cut || r.site.trim() || "this site"}`} maxLength={MAX_LINK_LABEL}
                           value={r.label} onChange={e => edit(i, { label: e.target.value })} />
                    <button type="button" className="del-btn del-btn-danger" aria-label={`Remove ${r.site.trim() || "this rule"}`}
                            title="Remove" onClick={() => { setRows(list => list.filter((_, j) => j !== i)); setMsg(null); }}>
                      <Icon name="trash" size={15} />
                    </button>
                  </div>
                  {why ? <div className="link-label-hint is-err">{why}</div>
                    : (cut || (!row.empty && !row.text)) && (
                      <div className="link-label-hint dim">
                        {cut && <>Saved as <code>{cut}</code></>}{cut && !row.text && " · "}{!row.text && "Give it a label"}
                      </div>
                    )}
                </li>
              );
            })}
          </ul>
        )}
        <div className="settings-actions">
          <button type="button" className="btn-secondary" disabled={rows.length >= MAX_LINK_LABELS}
                  onClick={() => { setRows(list => [...list, { site: "", label: "" }]); setMsg(null); }}>
            <Icon name="plus" size={14} />Add a label
          </button>
          <button type="submit" className="btn-primary" disabled={saving || !dirty || blocked}>
            {saving ? "Saving…" : "Save"}
          </button>
          {dirty && (
            <button type="button" className="btn-ghost" onClick={() => { setRows(fromSaved()); setMsg(null); }}>
              Discard changes
            </button>
          )}
        </div>
        {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="alert">{msg.text}</div>}
      </form>
    </div>
  );
}

/* Settings → Appearance: the border a rated person's card takes on
   Creators, by band (config.json's rating_colors, docs/API.md "Rating
   colors"). Everything here is a draft until Save; Reset to defaults puts
   the defaults in the draft. Each band shows a sample card. */
function RatingColorsCard({ saved, onSaved, msg, setMsg, onDirty }) {
  const [draft,  setDraft]  = useState(saved);
  const [saving, setSaving] = useState(false);
  const bands = draft.bands;
  const problem = bandsProblem(bands);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  useReportDirty(onDirty, "Rating colors", dirty);

  function edit(next) {
    setDraft(d => ({ ...d, ...next }));
    setMsg(null);
  }
  const editBand = (i, change) => edit({ bands: bands.map((b, j) => (j === i ? { ...b, ...change } : b)) });

  async function save(e) {
    e.preventDefault();
    if (problem) return;
    setSaving(true);
    setMsg(null);
    try {
      const r = await saveSettings({ rating_colors: draft });
      if (r?.ok) { onSaved(); setMsg({ ok: true, text: "Saved. The Creators page shows these colors." }); }
      else setMsg({ ok: false, text: r?.error || "Save failed." });
    } catch (err) {
      setMsg({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  }

  const added = withBand(bands);
  const isDefault = JSON.stringify(draft) === JSON.stringify(DEFAULT_RATING_COLORS);
  return (
    <div className="card" id="rating-colors">
      <div className="card-title">Rating colors</div>
      <p className="page-lede">
        A rated person&rsquo;s card on Creators takes the color of the highest band at or below their rating.
      </p>
      <form className="insta-form" onSubmit={save}>
        <label className="dl-toggle">
          <input type="checkbox" checked={draft.enabled} onChange={e => edit({ enabled: e.target.checked })} />
          <span>Color the border of a rated person&rsquo;s card</span>
        </label>
        <ul className="route-list rating-bands" aria-label="Rating bands">
          {bands.map((b, i) => {
            const top = i === bands.length - 1;
            // What it covers: up to the next band's start (the top band, to 5 stars).
            const reach = top ? "Top band" : bands[i + 1].min > b.min ? `Up to ${starsShort(bands[i + 1].min - 1)}★` : "";
            return (
              <li key={i} className="rating-band">
                <input type="color" className="rating-band-color" value={b.color}
                       aria-label={`Color from ${starsShort(b.min)} stars`}
                       onChange={e => editBand(i, { color: e.target.value.toLowerCase() })} />
                <label className="rating-band-min">
                  <span>From</span>
                  <select className="sort-select" value={b.min} aria-label={`Band ${i + 1} starts at`}
                          onChange={e => editBand(i, { min: Number(e.target.value) })}>
                    {Array.from({ length: MAX_RATING }, (_, n) => n + 1).map(n => (
                      <option key={n} value={n}>{starsShort(n)}★</option>
                    ))}
                  </select>
                </label>
                <span className={`rating-sample is-rated${top ? " is-top-band" : ""}${draft.enabled ? "" : " is-off"}`}
                      style={{ "--rating-color": b.color }}>
                  <Stars rating={b.min} />
                  <span className="creator-sub" title={reach}>{reach}</span>
                </span>
                <button type="button" className="del-btn del-btn-danger" disabled={bands.length <= 1}
                        aria-label={`Remove the band from ${starsShort(b.min)} stars`} title="Remove"
                        onClick={() => edit({ bands: bands.filter((_, j) => j !== i) })}>
                  <Icon name="trash" size={15} />
                </button>
              </li>
            );
          })}
        </ul>
        {problem && <div className="link-label-hint is-err">{problem}</div>}
        <div className="settings-actions rating-actions">
          <button type="button" className="btn-secondary" disabled={!added} onClick={() => edit({ bands: added })}
                  title={added ? "A band half a star above the last" : "The last band starts at 5 stars, or there are 10"}>
            <Icon name="plus" size={14} />Add a band
          </button>
          <button type="submit" className="btn-primary" disabled={saving || !dirty || !!problem}>
            {saving ? "Saving…" : "Save"}
          </button>
          <button type="button" className="btn-ghost" disabled={isDefault} onClick={() => edit(DEFAULT_RATING_COLORS)}>
            Reset to defaults
          </button>
          {dirty && (
            <button type="button" className="btn-ghost" onClick={() => { setDraft(saved); setMsg(null); }}>
              Discard changes
            </button>
          )}
        </div>
        {msg && <div className={`msg ${msg.ok ? "ok" : "err"}`} role="alert">{msg.text}</div>}
      </form>
    </div>
  );
}

const TABS = [
  { id: "library",    label: "Library",    icon: "folder" },
  { id: "profiles",   label: "Libraries",  icon: "vault" },
  { id: "sync",       label: "Sync",       icon: "refresh" },
  { id: "tools",      label: "Tools",      icon: "download" },
  { id: "appearance", label: "Appearance", icon: "palette" },
  { id: "about",      label: "About",      icon: "info" },
];
// Cards linked to from elsewhere (/settings#downloaders), and their tab.
// "downloads" is the Tools tab's old name; a tool's login is #login-<tool>.
const ANCHORS = { "rating-colors": "appearance", downloads: "tools", downloaders: "tools", "bio-import": "tools", "link-labels": "tools",
  "open-links": "tools", "link-routing": "tools", presets: "sync", "download-defaults": "sync", "slim-metadata": "sync", "profile-only": "sync" };

function tabOf(hash) {
  const h = hash.replace(/^#/, "");
  if (h.startsWith("login-")) return "tools";
  return TABS.some(t => t.id === h) ? h : ANCHORS[h] || "library";
}

/* Cards changed once and then left alone, folded under one line
   (#ui-declutter). A link to a card inside (#slim-metadata) opens it
   first: a layout effect, so before the card's own effect scrolls to it. */
/* A tool's login, in a word, for its fold's summary. */
function loginSum(session) {
  if (session?.mode === "cookies") return `cookies from ${session.browser || "a browser"}${session.profile ? ` (${session.profile})` : ""}`;
  if (session?.mode === "login") return `signed in as ${session.user}`;
  return "no login";
}

// The folds open in this visit, by title: a save reloads the settings and
// remounts them, and the one being edited stays open.
const openFolds = new Set();

function SettingsMore({ title, sum, children }) {
  const ref = useRef(null);
  const location = useLocation();
  useLayoutEffect(() => {
    const id = location.hash.slice(1);
    if (id && ref.current && [...ref.current.querySelectorAll("[id]")].some(e => e.id === id)) ref.current.open = true;
  }, [location.hash, location.key]);
  return (
    <details className="settings-more" ref={ref} open={openFolds.has(title) || undefined}
             onToggle={e => { if (e.currentTarget.open) openFolds.add(title); else openFolds.delete(title); }}>
      <summary><Icon name="chevDown" size={14} className="settings-more-chev" /><span className="settings-more-title">{title}</span>
        {sum && <span className="settings-more-sum">{sum}</span>}</summary>
      <div className="settings-more-body">{children}</div>
    </details>
  );
}

export default function Settings({ onQuit }) {
  const { refreshKey } = useScan();
  const { data: config, error, reload } = useApi(getConfig, refreshKey);
  const { hash } = useLocation();
  const tab = tabOf(hash);
  const [quitAsk, setQuitAsk] = useState(false);
  const quitRef = useRef(null);
  useEffect(() => {
    if (!quitAsk) return;
    quitRef.current?.focus();
    function onKey(e) { if (e.key === "Escape") setQuitAsk(false); }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [quitAsk]);
  // Lives here, not in the editor: a save remounts the editor (see key below)
  // and the confirmation must survive that.
  const [msg, setMsg] = useState(null);   // { ok, text }
  const [notes, setNotes] = useState({});  // the same, per settings card below
  const note = name => ({ msg: notes[name] || null, setMsg: m => setNotes(n => ({ ...n, [name]: m })) });
  // The cards with unsaved edits, by name: leaving the page asks first.
  // Another tab of Settings is the same page (its hash), and keeps them.
  const [dirty, setDirty] = useState({});
  const onDirty = useCallback((name, d) => setDirty(m => (!!m[name] === d ? m : { ...m, [name]: d })), []);
  const unsavedCards = Object.keys(dirty).filter(k => dirty[k]);
  const unsaved = useUnsaved(unsavedCards.length > 0);

  return (
    <PageFrame className="settings-page">
      <PageHeader title="Settings" />
      <div className="settings-layout">
        <nav className="settings-tabs" aria-label="Settings sections">
          {TABS.map(t => (
            <Link key={t.id} to={{ hash: `#${t.id}` }} replace className={`settings-tab${tab === t.id ? " active" : ""}`}
                  aria-current={tab === t.id ? "page" : undefined}>
              <Icon name={t.icon} size={15} />{t.label}
            </Link>
          ))}
          {onQuit && (
            <div className="settings-quit-wrap">
              {quitAsk ? (
                <div className="settings-quit-ask">
                  <span>Stop FeedVault?</span>
                  <button type="button" className="btn-secondary" onClick={() => setQuitAsk(false)}>Cancel</button>
                  <button type="button" ref={quitRef} className="btn-danger" onClick={onQuit}>Quit</button>
                </div>
              ) : (
                <button
                  type="button"
                  className="settings-tab settings-quit"
                  onClick={() => setQuitAsk(true)}
                  title="Stop the backend and close the app"
                >
                  <Icon name="power" size={15} />Quit
                </button>
              )}
            </div>
          )}
        </nav>
        <div className="settings-pane">
          {/* Every tab but Appearance stays mounted while hidden, so unsaved
              edits in a card survive a look at another tab. Leaving the theme
              editor puts the saved theme back, so that one unmounts. */}
          {tab === "appearance" && <AppearanceSettings />}
          {!config ? (
            tab !== "appearance" && <div className="card"><div className="empty">{error ? `Could not load settings: ${error.message}` : "Loading…"}</div></div>
          ) : (
            <>
              <div className="settings-group" hidden={tab !== "library"}>
                {/* Keyed on the saved list so a refresh from the backend resets the editor. */}
                <RootsEditor
                  key={(config.media_roots || []).join("\n")}
                  saved={config.media_roots || []}
                  onSaved={reload}
                  msg={msg}
                  setMsg={setMsg}
                  onDirty={onDirty}
                />
                <SettingsMore title="Last scan" sum="counts and errors of the latest scan"><LastScan /></SettingsMore>
              </div>
              <div className="settings-group" hidden={tab !== "profiles"}>
                <ProfileSettings onDirty={onDirty} />
              </div>
              <div className="settings-group" hidden={tab !== "tools"}>
                {/* Each tool's login and pace is in its line: set once, read rarely. */}
                <DownloadersCard saved={config.tools || {}} onSaved={reload} onDirty={onDirty} logins={{
                  instaloader: {
                    sites: "Instagram", login: loginSum(config.instaloader?.session),
                    form: <InstaloaderCard key={JSON.stringify(config.instaloader)} saved={config.instaloader || {}} onSaved={reload} onDirty={onDirty} />,
                  },
                  ...Object.fromEntries(Object.keys(COOKIE_TOOLS).map(t => [t, {
                    sites: COOKIE_TOOLS[t].short, login: loginSum(config[t]?.session),
                    form: <CookiesCard key={`${t}:${JSON.stringify(config[t])}:${t === "yt-dlp" ? config.youtube_max_seconds : ""}`} tool={t}
                                       saved={config[t] || {}} maxSeconds={config.youtube_max_seconds} onSaved={reload} {...note(t)} onDirty={onDirty} />,
                  }])),
                  ffmpeg: { sites: "video frames" },
                }} />
                <SettingsMore title="Link settings" sum="where links open, which tool each site goes to, link labels, link-in-bio import">
                  <OpenLinksCard saved={config.open_links ?? null} onSaved={reload} />
                  <RoutesCard key={JSON.stringify(config.routes)} saved={config.routes || {}} onSaved={reload} {...note("routes")} onDirty={onDirty} />
                  <LinkLabelsCard key={JSON.stringify(config.link_labels)} saved={config.link_labels || {}} onSaved={reload}
                                  {...note("link_labels")} onDirty={onDirty} />
                  <BioImportCard on={config.bio_import === true} onSaved={reload} />
                </SettingsMore>
              </div>
              <div className="settings-group" hidden={tab !== "sync"}>
                <PresetsCard blocks={config.source_defaults || []} config={config} onSaved={reload} />
                <SchedulesCard paused={config.schedules_paused === true} onSaved={reload} />
                <DesktopCard on={config.desktop_notifications === true} onSaved={reload} />
                <SettingsMore title="More sync settings" sum="profile-only platforms, metadata files">
                  <ProfileOnlyCard listed={config.profile_only_platforms || []} platforms={config.platforms || []} onSaved={reload} />
                  <MetadataCard current={Object.fromEntries(["instaloader", "gallery-dl", "yt-dlp"].map(t => [t, config[t]?.metadata]))}
                                ffmpeg={config.ffmpeg !== false} onSaved={reload} />
                </SettingsMore>
              </div>
              <div className="settings-group" hidden={tab !== "appearance"}>
                <RatingColorsCard key={JSON.stringify(config.rating_colors)} saved={config.rating_colors || DEFAULT_RATING_COLORS}
                                  onSaved={reload} {...note("rating_colors")} onDirty={onDirty} />
              </div>
              <div className="settings-group" hidden={tab !== "about"}>
                <div className="card">
                  <div className="card-title">About</div>
                  <div className="kv-row">
                    <span className="kv-key">data directory</span>
                    <code className="kv-val">{config.data_directory || "—"}</code>
                  </div>
                  <div className="kv-row">
                    <span className="kv-key">version</span>
                    <code className="kv-val">{config.version || "—"}</code>
                  </div>
                </div>
                <div className="card">
                  <div className="card-title">Browser userscript</div>
                  <p className="page-lede">
                    Adds a small movable FeedVault bubble on Instagram, X and TikTok (Save post, Add
                    profile, Sync now), a Save on grid tiles, and marks the posts you already have. It needs <a href="https://www.tampermonkey.net/" className="text-link" target="_blank" rel="noopener noreferrer">Tampermonkey</a> or <a href="https://violentmonkey.github.io/" className="text-link" target="_blank" rel="noopener noreferrer">Violentmonkey</a> in your browser.
                    Installed from here, it talks to this instance, and replaces a FeedVault userscript
                    installed from another port.
                  </p>
                  {/* A server route, not a dashboard page: a plain link, which the extension takes over. */}
                  <a href="/userscript/feedvault.user.js" className="btn-secondary" target="_blank" rel="noopener noreferrer">
                    <Icon name="download" size={14} />Install the browser userscript
                  </a>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
      <DiscardDialog open={unsaved.asking} onDiscard={unsaved.discard} onKeep={unsaved.keep}>
        <p>Not saved: {unsavedCards.join(", ")}.</p>
      </DiscardDialog>
    </PageFrame>
  );
}
