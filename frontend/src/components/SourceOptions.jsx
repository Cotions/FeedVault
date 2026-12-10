import { useId, useState } from "react";
import { Link } from "react-router-dom";
import { getScripts } from "../lib/api";
import { useApi } from "../lib/useApi";
import {
  FIRST_POSTS_MAX, MEDIA, SCHEDULES, differences, differsFrom, firstPostsEach, kindEffect, kindLabel, mediaEffect, metadataEffect,
  metadataLabel, needsLogin, resetTo, scriptHref, toggleKind, today,
} from "../lib/sourceOptions";
import { cookiesSession } from "../lib/browserProfiles";
import BrowserPick from "./BrowserPick";
import Icon from "./Icon";
import { Segmented, SettingRow, SettingSection, Toggle } from "./SettingsForm";

const cap = s => (s ? s[0].toUpperCase() + s.slice(1) : s);

// The sections, in order: [key, title, one line on what they hold].
const SECTIONS = [
  ["what", "What to download", "Which parts of the profile a sync fetches, and which files it keeps."],
  ["history", "How far back", "Where its history starts: a date, and what the first sync fetches."],
  ["schedule", "Schedule", "When it syncs on its own, without a click on Sync."],
  ["files", "Files", "What a sync writes beside the media."],
  ["advanced", "Advanced", "The login a sync uses and the command it runs. Rarely changed."],
];

// Filtering shows the form only from this many rows on.
const FILTER_FROM = 8;

/* A set of download options, as far as the tool and platform let one
   choose: content kinds, images or videos, a date floor, the first sync,
   schedule, metadata files, then (Advanced, folded) login and command.
   Laid out as a settings page (components/SettingsForm.jsx): sections in
   cards, a row per option with what it does written under its name.
   It is a preset's form (Settings → Presets) and a source's own (Custom).

   ``base``: the platform's Default, as a form, when this is set over it
   (a named preset, a source's own options): a row that differs shows a
   dot and a Reset of its own, and the head counts them with Reset all.
   ``firstSync``: "only the last N posts" is offered (a preset, or a
   source that has not synced yet). ``metadata``: { setting, ffmpeg }, for
   the Metadata files choice. ``session``: the one a sync would use as
   saved, for the login hint. */
export default function SourceOptions({ tool, platform, target, choices, session, form, onChange, firstSync = true, metadata = null,
                                        base = null, baseLabel = "Default" }) {
  const id = useId();
  const [query, setQuery] = useState("");
  const [advanced, setAdvanced] = useState(() => !!form.script || !!form.session
    || (!!base && (differsFrom(form, base, "script") || differsFrom(form, base, "session"))));
  const each = firstPostsEach(tool, form.content, platform, target);
  const set = patch => onChange({ ...form, ...patch });
  const login = needsLogin(form, choices, session);
  const setting = metadata?.setting || "full";
  const modes = choices.metadata || [];
  const scripted = !!form.script;
  // A script runs instead of the tool's command: the choices it replaces
  // are dimmed and off (#149); the schedule still applies. Download stays
  // open while it needs a login the sync lacks: unticking is the way out.
  const unusedWhy = "Not used: the script runs instead";
  const changed = f => differsFrom(form, base, f);
  const reset = f => () => onChange(resetTo(form, base, f, choices));

  const rows = [];
  for (const k of choices.content) {
    const label = cap(kindLabel(platform, k));
    rows.push({
      key: `kind:${k}`, section: "what", field: `kind:${k}`, label,
      help: `${kindEffect(platform, k)}${choices.login.includes(k) ? " · needs a login" : ""}`,
      unused: scripted && !login.length,
      control: rid => <Toggle id={rid} checked={form.content.includes(k)} disabled={scripted && !login.length}
                              onChange={() => onChange(toggleKind(form, k))} />,
      labelled: true,
    });
  }
  if (choices.media) {
    rows.push({
      key: "media", section: "what", field: "media", label: "Images or videos", help: mediaEffect(tool, form.media), unused: scripted,
      keywords: "images videos pictures",
      control: () => (
        <Segmented label="Images or videos" value={form.media} disabled={scripted} onChange={media => set({ media })}
                   options={MEDIA.map(([v]) => ({ value: v, label: v === "all" ? "Images and videos" : `${cap(v)} only` }))} />
      ),
    });
  }
  rows.push({
    key: "since", section: "history", field: "since", label: "Not older than", unused: scripted, keywords: "date since",
    help: form.since ? "posts from before this day are never downloaded" : "no limit: as far back as the profile goes",
    control: rid => (
      <span className="setting-inline">
        <input id={rid} type="date" className="setting-date" min="1970-01-01" max={today()} value={form.since} disabled={scripted}
               onChange={e => set({ since: e.target.value })} />
        {form.since && !scripted && <button type="button" className="btn-link" onClick={() => set({ since: "" })}>Clear</button>}
      </span>
    ),
    labelled: true,
  });
  if (firstSync && choices.first_posts) {
    rows.push({
      key: "first", section: "history", field: "first", label: "First sync", unused: scripted, keywords: "last posts number",
      help: form.first === "last"
        ? `the last ${form.count || "N"} posts${each}${each ? ` (up to ${each.includes("kind") ? form.content.length : "a few"} × the number)` : ""}; later syncs only fetch newer ones`
        : "every post down to the newest one FeedVault already has from the profile",
      control: () => (
        <span className="setting-inline">
          <Segmented label="First sync" value={form.first} disabled={scripted}
                     onChange={first => set(first === "last" ? { first, count: form.count || "50" } : { first })}
                     options={[{ value: "new", label: "New posts" }, { value: "last", label: "Only the last…", name: "Only the last N posts" }]} />
          {form.first === "last" && (
            <input type="number" min="1" max={FIRST_POSTS_MAX} step="1" className="setting-count" aria-label="Number of posts"
                   value={form.count} disabled={scripted} onChange={e => set({ first: "last", count: e.target.value })} />
          )}
        </span>
      ),
    });
  }
  rows.push({
    key: "schedule", section: "schedule", field: "schedule", label: "Sync on its own",
    help: SCHEDULES.find(([v]) => v === form.schedule)?.[2] || "", keywords: "schedule hourly daily weekly off",
    control: () => (
      <Segmented label="Schedule" value={form.schedule} onChange={schedule => set({ schedule })}
                 options={SCHEDULES.map(([v, label]) => ({ value: v, label: cap(label) }))} />
    ),
  });
  if (modes.length > 1) {
    rows.push({
      key: "metadata", section: "files", field: "metadata", label: "Metadata files", unused: scripted, keywords: "json captions",
      help: metadataEffect(tool, form.metadata || setting),
      control: () => (
        <Segmented label="Metadata files a sync writes" value={form.metadata} disabled={scripted} onChange={m => set({ metadata: m })}
                   options={[{ value: "", label: `As in Settings (${metadataLabel(setting)})`, name: `As in Settings (${metadataLabel(setting)})` },
                             ...modes.map(m => ({ value: m, label: cap(metadataLabel(m)) }))]} />
      ),
      extra: metadata?.ffmpeg === false && (form.metadata || setting) === "none" ? <NoFfmpeg /> : null,
    });
  }
  rows.push({
    key: "session", section: "advanced", field: "session", label: "Login", unused: scripted, keywords: "cookies browser session account",
    help: SESSION_EFFECT[form.session?.mode || ""],
    control: () => <SessionPicker value={form.session} onChange={s => set({ session: s })} disabled={scripted} />,
  });
  rows.push({
    key: "script", section: "advanced", field: "script", label: "Command", keywords: "script program",
    help: form.script ? "a script runs instead of the tool, with the profile's target and folder; the schedule still applies"
      : `${tool}'s own command, with the options above`,
    control: () => <ScriptPicker tool={tool} value={form.script} onChange={script => set({ script })} />,
    wide: true,
  });

  const q = query.trim().toLowerCase();
  const sectionTitle = Object.fromEntries(SECTIONS.map(([k, t]) => [k, t]));
  const match = r => !q || `${r.label} ${r.help} ${r.keywords || ""} ${sectionTitle[r.section]}`.toLowerCase().includes(q);
  const shown = rows.filter(match);
  const diff = base ? differences(form, base, choices) : [];

  return (
    <div className="settings-form">
      {(rows.length >= FILTER_FROM || diff.length > 0) && (
        <div className="settings-form-bar">
          {rows.length >= FILTER_FROM && (
            <span className="settings-filter">
              <Icon name="search" size={14} />
              <input type="search" className="settings-filter-input" placeholder="Filter options" aria-label="Filter options"
                     value={query} onChange={e => setQuery(e.target.value)}
                     onKeyDown={e => { if (e.key === "Escape" && query) { e.stopPropagation(); setQuery(""); } }} />
            </span>
          )}
          <div className="page-head-spacer" />
          {diff.length > 0 && (
            <span className="settings-diff">
              <span className="setting-dot" aria-hidden="true" />
              {diff.length === 1 ? "1 setting differs" : `${diff.length} settings differ`} from {baseLabel}
              <button type="button" className="btn-link" onClick={() => onChange({ ...base })}>Reset all</button>
            </span>
          )}
        </div>
      )}
      {SECTIONS.map(([key, title, lede]) => {
        const mine = shown.filter(r => r.section === key);
        if (!mine.length) return null;
        const fold = key === "advanced";
        const changedHere = mine.filter(r => changed(r.field)).length;
        return (
          <SettingSection key={key} title={title} lede={lede} collapsible={fold} open={!fold || advanced || !!q}
                          onToggle={() => setAdvanced(a => !a)}
                          badge={fold && !advanced && !q && changedHere > 0
                            ? <span className="setting-section-badge">{changedHere} changed</span> : null}>
            {mine.map(r => {
              const rid = `${id}-${r.key}`;
              return (
                <SettingRow key={r.key} label={r.label} help={r.help} labelFor={r.labelled ? rid : undefined} wide={r.wide}
                            changed={changed(r.field)} onReset={reset(r.field)} baseLabel={baseLabel}
                            unused={!!r.unused} unusedWhy={unusedWhy} extra={r.extra}>
                  {r.control(rid)}
                </SettingRow>
              );
            })}
            {key === "what" && login.length > 0 && (
              <div className="msg err setting-note" role="alert">
                {login.map(k => kindLabel(platform, k)).join(", ")} need a logged-in session: set one under Advanced → Login, or in{" "}
                <Link to={`/settings#login-${tool}`} className="text-link">Settings → Tools</Link>.
              </div>
            )}
            {key === "advanced" && scripted && (
              <p className="setting-note dim">
                With a script, the options above are not used; the schedule is. See{" "}
                <Link to={scriptHref(form.script)} className="text-link">Scripts</Link>.
              </p>
            )}
          </SettingSection>
        );
      })}
      {!shown.length && <div className="empty settings-empty">No option matches &ldquo;{query}&rdquo;.</div>}
    </div>
  );
}

/* yt-dlp's "none" embeds the metadata with ffmpeg: with none found its
   syncs write the files (full) instead, and say so in their log. */
export function NoFfmpeg() {
  return (
    <span className="dl-warn" role="note">
      ffmpeg not found: yt-dlp writes the metadata files (full) instead until FeedVault finds it, see{" "}
      <Link to="/settings#downloaders" className="text-link">Settings → Tools</Link>.
    </span>
  );
}

/* The login a sync uses: the tool's, from Settings → Tools (null), or the
   preset's or source's own: none, or a browser's cookies, with the
   browser profile they come from. One made elsewhere (a saved instaloader
   session, through the API) stays as it is until another is picked. */
const SESSION_EFFECT = {
  "": "the tool’s, set in Settings → Tools",
  none: "public posts only, whatever Settings says",
  cookies: "its own: the tool reads that browser’s cookies itself",
  login: "its own saved instaloader session",
};
function SessionPicker({ value, onChange, disabled }) {
  const mode = value?.mode || "";
  const pick = m => onChange(m === "" ? null : m === "cookies" ? cookiesSession("firefox", "") : m === "none" ? { mode: m } : value);
  return (
    <span className="setting-inline setting-session">
      <select className="sort-select" aria-label="Login a sync uses" value={mode} disabled={disabled} onChange={e => pick(e.target.value)}>
        <option value="">As in Settings</option>
        <option value="none">No login</option>
        <option value="cookies">My browser&rsquo;s login</option>
        {mode === "login" && <option value="login">instaloader session of {value.user}</option>}
      </select>
      {mode === "cookies" && (
        <BrowserPick className="sort-select" browser={value.browser} profile={value.profile || ""} disabled={disabled}
                     onChange={p => onChange(cookiesSession(p.browser, p.profile))} />
      )}
    </span>
  );
}

// A script's line in the picker: short, its reason (if any) shown below it.
const OPTION_MAX = 60;
function scriptLabel(sc) {
  const text = `${sc.id}${sc.name && sc.name !== sc.id ? ` · ${sc.name}` : ""}`;
  return text.length > OPTION_MAX ? `${text.slice(0, OPTION_MAX - 1)}…` : text;
}

/* Which command a sync runs: the tool's own (the options above), or a
   script from the Scripts page, grouped by what it runs. A script that runs
   another tool FeedVault locks (its ``group``) is not offered: a source's
   sync runs in its own tool's lock group, with that tool's pause, so it
   would run that tool beside its own syncs and without their pause (the
   backend refuses it too, docs/API.md "On a source"). A refused one is
   listed apart and cannot be picked; one gone from disk, refused or running
   another tool stays shown when it is the current one, with why its syncs
   fail. */
function ScriptPicker({ tool, value, onChange }) {
  const { data, error } = useApi(getScripts);
  const scripts = data?.scripts || [];
  const current = scripts.find(sc => sc.id === value);
  const usable = scripts.filter(sc => !sc.refused);
  const own = usable.filter(sc => sc.group === tool);
  const any = usable.filter(sc => sc.group === "scripts");
  const others = usable.filter(sc => sc.group !== tool && sc.group !== "scripts");
  const refused = scripts.filter(sc => sc.refused);
  const otherTools = [...new Set(others.map(sc => sc.group))].sort();
  const foreign = current && !current.refused && others.includes(current);
  const option = (sc, disabled = false) => (
    <option key={sc.id} value={sc.id} disabled={disabled} title={sc.name || sc.id}>
      {scriptLabel(sc)}{sc.refused ? " · refused" : ""}
    </option>
  );
  return (
    <span className="script-picker">
      <select className="sort-select script-pick" value={value} onChange={e => onChange(e.target.value)}
              aria-label="Command a sync runs" disabled={!data && !value}>
        <option value="">{tool}&rsquo;s own command, with the options above</option>
        {value && !current && <option value={value}>{value} · not found</option>}
        {own.length > 0 && <optgroup label={`Runs ${tool}`}>{own.map(sc => option(sc))}</optgroup>}
        {any.length > 0 && <optgroup label="Runs another program (not a downloader)">{any.map(sc => option(sc))}</optgroup>}
        {foreign && <optgroup label={`Runs ${current.group}, not ${tool}`}>{option(current)}</optgroup>}
        {refused.length > 0 && (
          <optgroup label="Refused (see Scripts)">
            {refused.map(sc => option(sc, sc.id !== value))}
          </optgroup>
        )}
      </select>
      {error && <span className="msg err source-msg" role="alert">Could not list the scripts: {error.message}</span>}
      {value && data && (current?.refused || foreign || !current) && (
        <span className="dl-warn script-pick-why" role="note">
          {current?.refused ? `${value}: refused: ${current.refused}. Its syncs fail.`
            : foreign ? `${value} runs ${current.group}, not ${tool}: its syncs fail. Pick one that runs ${tool}.`
              : `${value}: no such script now. Its syncs fail.`}
        </span>
      )}
      {others.length > 0 && (
        <span className="dim script-pick-note">
          {others.length === 1 ? "1 script runs" : `${others.length} scripts run`} {otherTools.join(", ")}, not shown:
          {" "}a sync runs in {tool}&rsquo;s lock group, with its pause between syncs.
        </span>
      )}
    </span>
  );
}
