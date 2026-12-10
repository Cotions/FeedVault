import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { getAuthors, getConfig, getPeople, getPosts, getSuggestions, getNew, markSeen, createPerson, mergePeople, linkAccounts, dismissSuggestion, createSource, saveSettings } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useLiveSearchParams } from "../lib/useLiveSearchParams";
import { useScan } from "../lib/scan";
import { useJobs } from "../lib/jobs";
import { useToast } from "../lib/toast";
import { useSelection } from "../lib/useSelection";
import { platformLabel, authorFeedPath, fmtBytes, fmtInt, plural } from "../lib/fmt";
import {
  accountChips, accountKey, accountRef, mergeSet, mergeStopping, accountText, attributeChoices, attributeFiltersOn, attributesMatch, countryFlag, countryName, filtersOn,
  matchedFormer, matches, namedPersonFinder, NO_FILTERS, notSynced, personPath, personText, sameNamed, suggestName, syncFilter, syncMatch,
} from "../lib/people";
import Icon from "../components/Icon";
import PlatformIcon from "../components/PlatformIcon";
import PersonAvatar from "../components/PersonAvatar";
import ConfirmDialog from "../components/ConfirmDialog";
import DiscardDialog from "../components/DiscardDialog";
import SelectionBar from "../components/SelectionBar";
import Suggestions from "../components/Suggestions";
import ActionMenu from "../components/ActionMenu";
import StateChips from "../components/StateChips";
import { useNoSync } from "../components/NoSync";
import { useMute } from "../lib/useMute";
import {
  AddSource, RemoveSourceDialog, ScriptWarning, SourcePresetDialog, SourceRow, SourceStatus, SyncAllBar,
} from "../components/Sources";
import { ERRORS, sourceName, useSources, useSyncAll } from "../lib/sources";
import { optionsSummary, presetName } from "../lib/sourceOptions";
import { failureHint, healthBadge } from "../lib/health";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { useUnsaved } from "../lib/unsaved";
import { useWindow } from "../lib/windowing";
import { Gap } from "../components/WinGap";
import CreatorSearch from "../components/CreatorSearch";
import { byRating, ratingFilter, ratingLabel, ratingStyle, starsShort } from "../lib/rating";

const SUGGESTIONS_SHOWN = 4;

/* How people are shown, kept in this browser: "portraits" (the default, a
   grid of 2:3 pictures as Stash shows performers) or "compact" (rows).
   Accounts linked to nobody are rows either way. */
const VIEW_KEY = "feedvault.creators.view";
const VIEWS = [["portraits", "Portraits"], ["compact", "Compact"]];
function storedView() {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    return v === "compact" || v === "portraits" ? v : null;
  } catch { return null; }
}
/* Not chosen yet: Portraits once at least half the people have a picture,
   else Compact. A grid of flat letters at 2:3 is mostly empty space (#259). */
function defaultView(people) {
  const pictured = people.filter(p => p.avatar).length;
  return people.length && pictured * 2 >= people.length ? "portraits" : "compact";
}
/* The people's order, kept in this browser too: by name (the default), or
   by rating, the highest first and the unrated last. */
const SORT_KEY = "feedvault.creators.sort";
function storedSort() {
  try { return localStorage.getItem(SORT_KEY) === "rating" ? "rating" : "name"; } catch { return "name"; }
}
// A card's height before any is measured (lib/windowing), by view.
const ESTIMATE = { portraits: 400, compact: 66 };

/* New person's "Also link": the accounts linked to no one whose handle or
   name holds a word of the name typed (3+ letters), or reads the same
   ("Juniper Vale": @juni.vale, @junipervale, @juniper.makes). Creating
   and linking is then one step (#259). */
const ALSO_SHOWN = 6;
const fold = t => (t || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
function alsoLink(name, accounts) {
  const words = fold(name).split(/[^a-z0-9]+/).filter(w => w.length >= 3);
  if (!words.length) return [];
  const whole = words.join("");
  return accounts.filter(a => {
    const text = [a.handle, a.name, ...(a.aliases || [])].map(t => fold(t).replace(/[^a-z0-9]+/g, "")).join(" ");
    return text.includes(whole) || words.some(w => text.includes(w));
  }).slice(0, ALSO_SHOWN);
}

const toggled = (list, k) => (list.includes(k) ? list.filter(x => x !== k) : [...list, k]);

// Person names are unique; a default that is taken gets " 2", " 3"…
function freeName(name, people) {
  const taken = new Set(people.map(p => p.name.toLowerCase()));
  if (!taken.has(name.toLowerCase())) return name;
  for (let i = 2; ; i++) if (!taken.has(`${name} ${i}`.toLowerCase())) return `${name} ${i}`;
}

/* A card's sources: which one to show (syncing, else a failed one, else
   the latest sync), its job, and those not syncing already. One set to
   Don't sync never runs: no status, Sync, preset or warning for it; nor
   does a profile only one (#218). */
function cardSync(all, jobOf) {
  const sources = (all || []).filter(s => !s.no_sync && !s.profile_only);
  if (!sources.length) return null;
  const jobs = sources.map(jobOf);
  const job = jobs.find(j => j?.state === "running") || jobs.find(Boolean) || null;
  const shown = sources[jobs.indexOf(job)]
    || sources.find(s => s.last_result?.state === "failed")
    || [...sources].sort((a, b) => (b.last_sync_at || 0) - (a.last_sync_at || 0))[0];
  return { shown, job, idle: sources.filter((s, i) => !jobs[i]), sources };
}

/* Where a card's syncs stand, in one small mark (#235): "syncing…" or
   "queued" while one runs, else "needs a look" when a source's last sync
   failed, its account changed (renamed, rate limited, not found, a login
   needed…), it failed 3+ times in a row or its script would fail. The
   mark's title says which; the details, Accept and the fixes are in
   Sources. Nothing when all is well. */
function lookReasons(sources) {
  return sources.flatMap(s => {
    const r = s.last_result;
    const badge = healthBadge(s.health)?.label || (r?.state === "failed" ? ERRORS[r.error] || "failed" : null);
    const hint = failureHint(r);
    const lines = [];
    if (badge) lines.push(`${sourceName(s)}: ${badge}${hint ? ` (${hint})` : ""}`);
    else if (s.health?.warning) lines.push(`${sourceName(s)}: ${s.health.warning}`);
    if (s.script_warning) lines.push(`${sourceName(s)}: script ${s.options?.script}: ${s.script_warning.reason}`);
    return lines;
  });
}

// A card's sync while one runs: "syncing…" or "queued".
function CardSyncMark({ sync }) {
  if (!sync?.job) return null;
  return <SourceStatus source={sync.shown} job={sync.job} compact />;
}

/* Why a source needs a look, in a word or two for its card (#294): its
   badge ("login needed", "not found"), "renamed?" for a new name to
   answer; null when all is well. A script that would fail has its own
   line on the card (CardWarnings). */
function lookShort(s) {
  if (s.health?.rename) return "renamed?";
  const r = s.last_result;
  return healthBadge(s.health)?.label || (r?.state === "failed" ? ERRORS[r.error] || "failed" : null)
    || (s.health?.warning ? "needs a look" : null);
}

/* A card's warning when a source needs a look: the reason, as a link to
   that source's row in Sources (opened and scrolled to it, #294). Its
   title lists every source's reason. Outside the card's own link. */
function CardLook({ sync }) {
  if (!sync || sync.job) return null;
  const bad = sync.sources.filter(lookShort);
  if (!bad.length) return null;
  const why = lookReasons(sync.sources);
  const more = bad.length - 1;
  return (
    <Link to={`?${new URLSearchParams({ source: bad[0].id, look: "1" })}`} className="card-look"
          title={`${why.join("\n")}\nOpen it in Sources`}>
      <Icon name="warn" size={11} />{lookShort(bad[0])}{more > 0 && ` +${more}`}
    </Link>
  );
}

// "Sync" of a card, in its ⋯ menu: every source of it not syncing already.
function syncItem(sync, onSync, name) {
  if (!sync) return null;
  const busy = !sync.idle.length;
  return { label: "Sync", icon: "refresh", disabled: busy, onSelect: () => sync.idle.forEach(onSync),
    title: busy ? "Its sync is queued or running; see Jobs" : `Download ${name}'s new posts` };
}

// A card's post count, said as one: "12 posts".
function PostCount({ count }) {
  return (
    <span className="creator-count post-count">
      {fmtInt(count || 0)}<span className="post-count-unit">{count === 1 ? " post" : " posts"}</span>
    </span>
  );
}

// Posts indexed since the last "Mark all seen" (docs/API.md "New posts").
function NewBadge({ count }) {
  if (!count) return null;
  return <span className="side-badge new-badge" title="New since you last marked them seen">{fmtInt(count)} new</span>;
}

// "Mark seen" of one card, in its ⋯ menu: its new posts stop being new,
// the others' stay.
function seenItem(fresh, name, onSeen) {
  return fresh?.count > 0 && { label: "Mark seen", icon: "check", onSelect: onSeen,
    title: `Mark ${name}'s ${plural(fresh.count, "new post")} seen` };
}

// A card's last line, outside its link (a link in a link is not allowed):
// why a source needs a look (CardLook), a source whose script would fail
// its next sync (the same line as on its row, its See Scripts link with
// it, #149; named when the card has several sources), and ``extra`` (an
// account's "Link to …?").
function CardWarnings({ sync, extra = null }) {
  const bad = (sync?.sources || []).filter(s => s.script_warning);
  const look = !!sync && !sync.job && sync.sources.some(lookShort);
  if (!bad.length && !extra && !look) return null;
  return (
    <span className="creator-card-warn">
      {(look || extra) && <span className="creator-card-foot">{look && <CardLook sync={sync} />}{extra}</span>}
      {bad.map(s => <ScriptWarning key={s.id} source={s} name={sync.sources.length > 1 ? sourceName(s) : null} />)}
    </span>
  );
}

// A card's labels on one line: the first few, cut to fit, and "+n" for
// the rest (the line's title names them all).
const LABELS_SHOWN = 3;
function CardLabels({ labels }) {
  if (!labels?.length) return null;
  const more = labels.length - LABELS_SHOWN;
  return (
    <span className="person-labels" title={`Labels: ${labels.join(", ")}`}>
      {labels.slice(0, LABELS_SHOWN).map(l => <span key={l} className="card-label">{l}</span>)}
      {more > 0 && <span className="card-label is-more">+{more}</span>}
    </span>
  );
}

// A card's accounts beside its name (lib/people accountChips): one small
// icon per platform, and "×n" when it has several; "+n" counts the
// accounts of the platforms past the first few. No handles: at a card's
// width they were cut to "@ju…" (#259). Each icon's title names its
// accounts; the person page lists them. None: nothing here, the stats
// line says "No profiles yet".
const accountLine = a => `${platformLabel(a.platform)} @${a.handle || a.id}`;
function CardAccounts({ accounts }) {
  if (!accounts.length) return null;
  const { chips, rest } = accountChips(accounts);
  return (
    <span className="person-chips">
      {chips.map(([a, ...more]) => (
        <span key={a.platform} className={`platform-chip person-platform${more.length ? " is-group" : ""}`}
              title={more.length ? `${platformLabel(a.platform)}: ${[a, ...more].map(x => `@${x.handle || x.id}`).join(", ")}` : accountLine(a)}>
          <PlatformIcon platform={a.platform} size={12} inChip />
          {more.length > 0 && <span className="person-platform-n">×{more.length + 1}</span>}
        </span>
      ))}
      {rest.length > 0 && (
        <span className="platform-chip person-platform is-more" title={rest.map(accountLine).join(", ")}>+{rest.length}</span>
      )}
    </span>
  );
}

/* A person's numbers, as ChannelVault's artist cards show them: the post
   count big, in the accent, its unit in small caps; under a hairline, a
   mono line of their rating and the size of their posts ("★4½ · 195.7 MB").
   The rating's star takes its band's color (--rating-color) when the card
   has one. A person with no account yet: one muted line instead, not
   "0 posts 0 B". */
function PersonStats({ person: p }) {
  const stars = p.rating ? (
    <span className="card-stars" role="img" aria-label={ratingLabel(p.rating)} title={ratingLabel(p.rating)}>
      ★{starsShort(p.rating)}
    </span>
  ) : null;
  if (!p.accounts.length) {
    return (
      <span className="person-stats is-empty">
        <span className="card-metric">{stars}{stars && <span className="card-metric-sep"> · </span>}No profiles yet</span>
      </span>
    );
  }
  return (
    <span className="person-stats">
      <span className="creator-count card-count">
        <span className="card-count-n">{fmtInt(p.count || 0)}</span>
        <span className="card-count-label">{p.count === 1 ? " post" : " posts"}</span>
      </span>
      <span className="card-metric">{stars}{stars && <span className="card-metric-sep"> · </span>}{fmtBytes(p.bytes)}</span>
    </span>
  );
}

/* A portrait's picture when the person has none: their newest post's
   thumbnail (one post asked for, once per card and per newest post: the
   people list has no post ids), else their initials on a soft gradient
   of a hue their name picks. */
const coverCache = new Map();   // "id:newest" → Promise of a thumbnail URL or null
function newestCover(p) {
  const key = `${p.id}:${p.newest}`;
  if (!coverCache.has(key)) {
    coverCache.set(key, getPosts({ person: p.id, limit: 1 })
      .then(r => r?.posts?.[0]?.cover?.url || null)
      .catch(() => null));
  }
  return coverCache.get(key);
}
const initials = name => (name || "?").trim().split(/\s+/).slice(0, 2).map(w => [...w][0] || "").join("").toUpperCase() || "?";
function nameHue(name) {
  let h = 0;
  for (const c of name || "") h = (h * 31 + c.codePointAt(0)) % 360;
  return h;
}
function PortraitFallback({ person: p }) {
  const want = !!(p.count && p.newest);
  const [cover, setCover] = useState(null);           // { key, url }
  const key = `${p.id}:${p.newest}`;
  useEffect(() => {
    if (!want) return undefined;
    let live = true;
    newestCover(p).then(url => { if (live) setCover({ key, url }); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [want, key]);
  const [broken, setBroken] = useState(null);
  const url = want && cover?.key === key ? cover.url : null;
  if (url && broken !== url) {
    return <img className="avatar-img is-portrait is-cover" src={url} alt="" aria-hidden="true" loading="lazy"
                decoding="async" draggable={false} onError={() => setBroken(url)} />;
  }
  return <span className="avatar-letter is-portrait is-initials" aria-hidden="true" data-letter={initials(p.name)}
               style={{ "--hue": nameHue(p.name) }} />;
}

function PersonCard({ person: p, index, settled, portrait, selectMode, selected, onToggle, sync, onSync, fresh, onSeen, muted, onMuted,
  onNoSync, flash, colors }) {
  const where = countryName(p.country);
  // Their rating's color on the border (Settings → Appearance); the stars say it too.
  const rated = ratingStyle(p.rating, colors);
  const mute = useMute({ muted: !!muted, whom: { person: p.id }, name: p.name, onDone: onMuted });
  const noSync = useNoSync({ on: !!p.no_sync, whom: { person: p.id }, name: p.name, onDone: onNoSync });
  const badges = <NewBadge count={fresh?.count} />;
  const body = (
    <>
      {portrait ? (
        // A fixed 2:3 box, the picture lazy-loaded in it: nothing moves as it comes.
        <span className="portrait-box">
          <PersonAvatar person={p} size="portrait" fallback={<PortraitFallback person={p} />} />
          <span className="portrait-badges">{badges}</span>
        </span>
      ) : <PersonAvatar person={p} />}
      <span className="creator-id">
        <span className="creator-name-row">
          <span className="creator-name">
            {p.country && <span className="person-flag" role="img" aria-label={where} title={where}>{countryFlag(p.country)}</span>}
            {p.name}
          </span>
          <CardAccounts accounts={p.accounts} />
        </span>
        <CardLabels labels={p.labels} />
        <StateChips name={p.name} muted={!!muted} noSync={notSynced(p)}
                    noSyncTitle={p.no_sync ? `${p.name} is set to Don't sync: nothing is downloaded from them. Sync again from their ⋯ menu`
                      : "Each of their accounts is set to Don't sync"} />
        <CardSyncMark sync={sync} />
      </span>
      {!portrait && (
        <span className="person-side">
          <PersonStats person={p} />
          {badges}
        </span>
      )}
    </>
  );
  // A portrait's numbers (PersonStats): under its link, the ⋯ menu at the
  // count's right; in select mode, inside the card's button, so a click
  // anywhere on the card toggles it (there are no buttons then).
  const stats = portrait && <PersonStats person={p} />;
  // One ⋯ menu, Sync first (when they have a source); none in select
  // mode, where a portrait is one button.
  const actions = !selectMode && (
    <>
      <ActionMenu label={`More for ${p.name}`} items={[
        syncItem(sync, onSync, p.name),
        seenItem(fresh, p.name, onSeen),
        "separator",
        muted != null && mute,
        noSync.item,
      ]} />
    </>
  );
  return (
    <div
      className={`creator-card person-card${portrait ? " is-portrait" : ""}${rated.className}${selected ? " is-selected" : ""}${flash ? " is-flash" : ""}`}
      data-index={index}
      data-rating={p.rating ?? undefined}
      style={settled && !rated.style ? undefined : { ...rated.style, ...(settled ? null : { animationDelay: `${Math.min(index, 30) * 25}ms` }) }}
    >
      {selectMode ? (
        <button type="button" className="creator-main" aria-pressed={selected} onClick={e => onToggle(e.shiftKey)}>
          {body}
          {stats}
        </button>
      ) : (
        <>
          <Link to={personPath(p.id)} className="creator-main" title={`Open ${p.name}`}>{body}</Link>
          {stats}
        </>
      )}
      {actions && <span className={portrait ? "portrait-actions" : "card-actions"}>{actions}</span>}
      <CardWarnings sync={sync} />
      {noSync.dialog}
    </div>
  );
}

// What an account card's source follows, in its ⋯ menu: "Preset…", or
// one item per source when it has several. Off while that source's sync
// is queued or running (its end would undo what changes now).
function presetItems(sync, onEdit) {
  if (!sync) return [];
  const label = s => `${sourceName(s)} (${s.tool})`;
  return sync.sources.filter(s => s.tool !== "none").map(s => {
    const idle = sync.idle.includes(s);
    const summary = optionsSummary(s);
    return {
      label: sync.sources.length === 1 ? "Preset…" : `Preset of ${label(s)}…`,
      icon: "settings",
      disabled: !idle,
      title: idle ? `${sourceName(s)} follows ${presetName(s)}${summary ? `: ${summary}` : ""}` : `${label(s)}: its sync is queued or running`,
      onSelect: () => onEdit(s),
    };
  });
}

function AccountCard({ account: a, index, settled, query, selectMode, selected, onToggle, sync, onSync, onEdit, onMake, fresh, onSeen, muted, onMuted,
  onNoSync, flash, named = null, onLinkTo, busy = false }) {
  const former = matchedFormer(a, query);
  const sub = `${a.name && a.name !== a.handle ? `${a.name} · ` : ""}${platformLabel(a.platform)}${former ? ` · was @${former}` : ""}`;
  const name = `@${a.handle || a.id}`;
  const known = a.id != null;                   // one without an id has no Review, Make a person, Mute or Don't sync
  const mute = useMute({ muted: !!muted, whom: { account: accountRef(a) }, name, onDone: onMuted });
  const noSync = useNoSync({ on: !!a.no_sync, whom: { account: accountRef(a) }, name, onDone: onNoSync });
  const body = (
    <>
      <span className="avatar-letter" aria-hidden="true">{(a.handle || a.name || "?").charAt(0).toUpperCase()}</span>
      <span className="creator-id">
        <span className="creator-name">{name}</span>
        <span className="creator-sub" title={sub}>{sub}</span>
        <StateChips name={name} muted={known && !!muted} noSync={!!a.no_sync} />
        <CardSyncMark sync={sync} />
      </span>
      <span className="person-stats">
        <PostCount count={a.count} />
        <NewBadge count={fresh?.count} />
      </span>
    </>
  );
  const selectable = selectMode && known;
  return (
    <div
      className={`creator-card${selected ? " is-selected" : ""}${flash ? " is-flash" : ""}`}
      data-index={index}
      style={settled ? undefined : { animationDelay: `${Math.min(index, 30) * 25}ms` }}
    >
      {selectable ? (
        <button type="button" className="creator-main" aria-pressed={selected} onClick={e => onToggle(e.shiftKey)}>
          {body}
        </button>
      ) : (
        <Link to={authorFeedPath(a.platform, a)} className="creator-main" title={`Show posts by ${name}`}>{body}</Link>
      )}
      {!selectMode && (
        // One ⋯ menu: Sync (when it has a source), Review, Preset, Make
        // creator (a person of its own, in one click) and the switches, so
        // the card stays one row and its lines keep their width (#235).
        <span className="card-actions">
          <ActionMenu label={`More for ${name}`} items={[
            syncItem(sync, onSync, name),
            known && { label: "Review", icon: "review", to: `/review?${new URLSearchParams({ platform: a.platform, author: a.id })}`,
                       title: `Review ${name}'s unreviewed posts` },
            ...presetItems(sync, onEdit),
            known && { label: "Make a person", icon: "userPlus", onSelect: onMake, title: `Make ${name} a person of its own` },
            seenItem(fresh, name, onSeen),
            "separator",
            known && muted != null && mute,
            known && noSync.item,
          ]} />
        </span>
      )}
      <CardWarnings sync={sync} extra={named && !selectMode && (
        <button type="button" className="btn-link card-link-to" disabled={busy} onClick={() => onLinkTo(a, named)}
                title={`Same name as ${named.name}: link ${name} to them`}>
          <Icon name="userPlus" size={12} />Link to {named.name}?
        </button>
      )} />
      {noSync.dialog}
    </div>
  );
}

/* "Also link" in a dialog: accounts to link with the person made, ticked
   or not. ``chosen``: their keys; ``onToggle(key)``. */
function AlsoLinkField({ accounts, chosen, onToggle, legend = "Also link" }) {
  if (!accounts.length) return null;
  return (
    <fieldset className="dialog-field also-link">
      <legend>{legend}</legend>
      {accounts.map(a => {
        const k = accountKey(a);
        return (
          <label key={k} className="also-link-item" title={`${platformLabel(a.platform)} · ${plural(a.count || 0, "post")}`}>
            <input type="checkbox" checked={chosen.includes(k)} onChange={() => onToggle(k)} />
            <PlatformIcon platform={a.platform} size={13} />
            <span className="also-link-handle">@{a.handle || a.id}</span>
            {a.name && a.name !== a.handle && <span className="creator-sub">{a.name}</span>}
          </label>
        );
      })}
    </fieldset>
  );
}

// "Sync these?": profile folders already downloaded with instaloader, offered
// as sources. Nothing is added until the user says so.
const MANAGE_KEY = "feedvault.creatorsSources";

/* A folder as the part that tells it apart: under a media root, the path
   in it ("pixel_bakery/"), else the whole path, cut from its start in CSS
   (#259); the title has it in full either way. */
function folderShown(folder, roots) {
  const root = (roots || []).map(r => r.replace(/\/+$/, "")).filter(r => folder.startsWith(`${r}/`))
    .sort((a, b) => b.length - a.length)[0];
  return root ? `${folder.slice(root.length + 1)}/` : folder;
}

function SourceSuggestions({ list, busy, onAdd, onAddAll, roots }) {
  const [all, setAll] = useState(false);
  if (!list?.length) return null;
  const shown = all ? list : list.slice(0, SUGGESTIONS_SHOWN);
  return (
    <section className="suggestions" aria-label="Source suggestions">
      <div className="suggestions-head">
        <h3 className="card-title">Sync these?</h3>
        <span className="page-count">{fmtInt(list.length)} instaloader folder{list.length === 1 ? "" : "s"} without a source</span>
        <div className="page-head-spacer" />
        {list.length > SUGGESTIONS_SHOWN && (
          <button type="button" className="btn-ghost" onClick={() => setAll(a => !a)}>
            {all ? "Show fewer" : `Show all ${fmtInt(list.length)}`}
          </button>
        )}
        <button type="button" className="btn-secondary" disabled={busy} onClick={onAddAll}>
          <Icon name="plus" size={13} />Add all
        </button>
      </div>
      <ul className="suggestion-list">
        {shown.map(s => (
          <li key={s.folder} className="suggestion source-suggestion">
            <div className="suggestion-accounts">
              <span className="chip platform-chip" title={platformLabel(s.platform)}><PlatformIcon platform={s.platform} size={12} inChip />@{s.target}</span>
              {s.person && <span className="suggestion-into">for <Link to={personPath(s.person.id)} className="text-link">{s.person.name}</Link></span>}
            </div>
            <div className="suggestion-why">
              <code className="source-folder is-tail" title={s.folder}><bdi>{folderShown(s.folder, roots)}</bdi></code>
              <span>{fmtInt(s.count)} posts indexed</span>
            </div>
            <div className="suggestion-actions">
              <button type="button" className="btn-secondary" disabled={busy} onClick={() => onAdd(s)}>
                <Icon name="plus" size={14} /> Add
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function suggestionBody(s) {
  return { tool: s.tool, target: s.target, folder: s.folder, account: s.account };
}

// A filter's <select> value: "any", "none" (not set), or "is:" and the value.
const pickValue = v => (v == null ? "any" : v === "" ? "none" : `is:${v}`);
const pickedValue = v => (v === "any" ? null : v === "none" ? "" : v.slice(3));

/* Gender, country and label filters for the people, beside the text
   filter: each offers what the people have (with how many), and "not
   set". One the people give no value for is left out, unless it is on.
   Sync: synced or set to Don't sync, people and accounts linked to nobody
   alike; shown once one is not synced, or while it is on. */
function AttributeFilters({ people, accounts, value, onChange }) {
  const c = useMemo(() => attributeChoices(people), [people]);
  const off = useMemo(() => people.filter(notSynced).length + accounts.filter(a => !a.person && a.no_sync).length,
    [people, accounts]);
  const all = people.length + accounts.filter(a => !a.person).length;
  const fields = [
    { key: "gender", label: "Gender", any: "Any gender", none: "Not set", list: c.genders, text: v => v },
    { key: "country", label: "Country", any: "Any country", none: "Not set", list: c.countries,
      text: v => `${countryFlag(v)} ${countryName(v)}` },
    { key: "label", label: "Label", any: "Any label", none: "No label", list: c.labels, text: v => v },
    // Rated at least n stars (half steps), offered from the highest anyone has down.
    { key: "rating", label: "Rating", any: "Any rating", none: "Not rated",
      list: c.ratedAtLeast.map((count, i) => ({ value: String(i + 1), count })).filter(o => o.count).reverse(),
      text: v => `${starsShort(Number(v))}★ or more` },
  ].filter(f => f.list.length || value[f.key] != null);
  const syncShown = off > 0 || value.sync != null;
  if (!fields.length && !syncShown) return null;
  return (
    <div className="feed-filters creator-filters" role="group" aria-label="Filter people">
      {syncShown && (
        <label className="filter">
          <span>Sync</span>
          <select className="sort-select" aria-label="Sync" value={value.sync || "any"}
                  onChange={e => onChange({ ...value, sync: syncFilter(e.target.value) })}>
            <option value="any">Any</option>
            <option value="on">Synced ({fmtInt(all - off)})</option>
            <option value="off">Not synced ({fmtInt(off)})</option>
          </select>
        </label>
      )}
      {fields.map(f => {
        const on = value[f.key];
        // The option of the value on, whatever its case (?label=travel shows "Travel").
        const listed = on ? f.list.find(o => o.value.toLowerCase() === on.toLowerCase()) : null;
        return (
          <label key={f.key} className="filter">
            <span>{f.label}</span>
            <select className="sort-select" value={pickValue(listed ? listed.value : on)}
                    onChange={e => onChange({ ...value, [f.key]: pickedValue(e.target.value) })}>
              <option value="any">{f.any}</option>
              {f.list.map(o => <option key={o.value} value={pickValue(o.value)}>{f.text(o.value)} ({fmtInt(o.count)})</option>)}
              {/* A value no one has any more (a label in the address): still shown while on. */}
              {on && !listed && <option value={pickValue(on)}>{f.text(on)} (0)</option>}
              <option value="none">{f.none} ({fmtInt(c.none[f.key])})</option>
            </select>
          </label>
        );
      })}
      {filtersOn(value) && (
        <button type="button" className="btn-ghost filter-clear" onClick={() => onChange(NO_FILTERS)}>Clear filters</button>
      )}
    </div>
  );
}

export default function Creators() {
  const { refreshKey } = useScan();
  const toast = useToast();
  const navigate = useNavigate();
  const [version, setVersion] = useState(0);                 // bumped after a link changes people
  const key = `${refreshKey}:${version}`;
  const authorsApi = useApi(getAuthors, key);
  const peopleApi  = useApi(getPeople, key);
  const suggestApi = useApi(getSuggestions, key);
  // New counts per card, again whenever the jobs poll's total moves.
  const { newCount, started } = useJobs();
  const newApi = useApi(getNew, `${key}:${newCount}`);
  const fresh = useMemo(() => {
    const m = new Map();
    for (const p of newApi.data?.by_person || []) m.set(`person:${p.id}`, p);
    for (const a of newApi.data?.by_account || []) m.set(`account:${accountKey(a)}`, a);
    return m;
  }, [newApi.data]);
  // Who is muted: null until /api/new has answered (no button before).
  const mutedSet = useMemo(() => newApi.data?.muted ? new Set([
    ...newApi.data.muted.people.map(id => `person:${id}`),
    ...newApi.data.muted.accounts.map(a => `account:${accountKey(a)}`),
  ]) : null, [newApi.data]);
  const reloadNew = newApi.reload;
  const onMuted = useCallback(() => { reloadNew(); started(); }, [reloadNew, started]);

  // Up to the newest one counted: a post indexed since stays new.
  async function markCardSeen(row, whom, name) {
    try {
      const r = await markSeen(row.until, whom);
      if (!r?.ok) { toast(r?.error || "Could not mark them seen.", "err"); return; }
      toast(`${name}: ${plural(row.count, "new post")} marked seen.`);
      newApi.reload();
      started();                               // the sidebar's count, now
    } catch (err) {
      toast(err.message, "err");
    }
  }
  const [params, setParams] = useLiveSearchParams();
  // The header's search (lib/search.js), in ?q=: the page's one search
  // box (#235). It narrows both grids, every name and handle, with the
  // links that match under them (CreatorSearch).
  const q = params.get("q") || "";
  const searching = !!q.trim();
  const clearSearch = () => setParams(prev => { const out = new URLSearchParams(prev); out.delete("q"); return out; }, { replace: true });
  const filter = searching ? q : "";
  // Gender, country and label filters: from the address at first (a
  // person's label links here with ?label=), kept in it as they change.
  const [attrs, setAttrs] = useState(() => ({
    gender: params.get("gender"), country: params.get("country"), label: params.get("label"),
    rating: ratingFilter(params.get("rating")), sync: syncFilter(params.get("sync")),
  }));
  const attrsOn = filtersOn(attrs);
  const filtering = !!filter || attrsOn;
  function changeAttrs(next) {
    setAttrs(next);
    setParams(prev => {
      const out = new URLSearchParams(prev);
      for (const k of Object.keys(NO_FILTERS)) {
        if (next[k] == null) out.delete(k);
        else out.set(k, next[k]);
      }
      return out;
    }, { replace: true });
  }
  const [busy,   setBusy]   = useState(false);
  const [merge,  setMerge]  = useState(null);                // { name, error, account? } while the dialog is open
  const [each,   setEach]   = useState(null);                // { error } while "One person each" asks
  const nameRef = useRef(null);
  const [adding, setAdding] = useState(null);                // { name, links, error }: "New person" dialog
  const addRef = useRef(null);
  const sources = useSources();
  const syncAll = useSyncAll();
  const [removing, setRemoving] = useState(null);           // the source to remove
  const [editing,  setEditing]  = useState(null);           // the source whose preset is asked
  const [addAll,   setAddAll]   = useState(null);           // { error } while that dialog is open
  const [newSource, setNewSource] = useState(false);         // the new source's field has something typed
  // A typed source is asked about before the app leaves the page; the
  // address changing on this page (?source= cleared) leaves it be.
  const unsaved = useUnsaved(newSource, (from, to) => from.pathname === to.pathname);

  const data = authorsApi.data;
  const peopleAll = useMemo(() => peopleApi.data || [], [peopleApi.data]);
  const [sort, setSort] = useState(storedSort);
  function changeSort(v) {
    setSort(v);
    try { localStorage.setItem(SORT_KEY, v); } catch { /* private mode */ }
  }
  const people = useMemo(() => {
    const list = peopleAll.filter(p => (!filter || matches(personText(p), filter)) && attributesMatch(p, attrs));
    return sort === "rating" ? [...list].sort(byRating) : list;
  }, [peopleAll, filter, attrs, sort]);
  // The rating colors of this install, for the cards' borders.
  const configApi = useApi(getConfig, refreshKey);
  const config = configApi.data;
  // Every schedule paused (Settings → Sync): said once above the sources,
  // with Resume, not on each row (#294).
  const paused = config?.schedules_paused === true;
  async function resumeSchedules() {
    setBusy(true);
    try {
      const r = await saveSettings({ schedules_paused: false });
      if (r?.ok === false) { toast(r.error || "Could not resume them.", "err"); return; }
      toast("Schedules resumed.");
      configApi.reload();
      sources.reload();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }
  const colors = config?.rating_colors;
  // An account linked to no one has no gender, country or label: none
  // passes those filters. The sync one, by its own switch.
  const unlinked = useMemo(() => {
    if (attributeFiltersOn(attrs)) return [];
    const list = (data || []).filter(a => !a.person && syncMatch(a, attrs.sync));
    return filter ? list.filter(a => matches(accountText(a), filter)) : list;
  }, [data, filter, attrs]);
  // An account linked to nobody named like a person: "Link to …?" on its card.
  const namedPerson = useMemo(() => namedPersonFinder(peopleAll), [peopleAll]);
  const total = (data || []).reduce((s, a) => s + (a.count || 0), 0);
  // Each grid renders the lines of cards near the viewport once it has many
  // (lib/windowing.js). The browser's find bar sees those only: the
  // header's search finds every name and handle.
  const [chosenView, setView] = useState(storedView);
  const view = chosenView || defaultView(peopleAll);
  const portraits = view === "portraits";
  function changeView(v) {
    setView(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* private mode */ }
  }
  const winPeople = useWindow(people.length, { estimate: ESTIMATE[view], grid: true });
  const winAccounts = useWindow(unlinked.length, { estimate: 66, grid: true });

  // One selection over both grids, in the order shown.
  const items = useMemo(() => [
    ...people.map(p => ({ id: `person:${p.id}`, person: p })),
    ...unlinked.map(a => ({ id: a.id != null ? `account:${accountKey(a)}` : null, account: a })),
  ], [people, unlinked]);
  const sel = useSelection(items, { resetKey: `${filter}|${JSON.stringify(attrs)}|${key}`, escapeBlocked: !!merge || !!each });

  // ?source=<id>, from a failed sync's notification (#123): that source's
  // row or card in view, and lit for a moment, as Links does a link saved
  // already. Nothing filtered or in select mode hides it.
  const asked = params.get("source");
  const [flash, setFlash] = useState(null);                  // the id of the source to point at
  const [askedSeen, setAskedSeen] = useState(null);
  if (asked !== askedSeen) {                                 // adjusting state during render, not in an effect
    setAskedSeen(asked);
    if (asked != null) {
      setFlash(Number(asked));
      setAttrs(NO_FILTERS);
      if (sel.active) sel.exit();
    }
  }
  // A search drops too, at once: the card asked for may not match it.
  useEffect(() => {
    if (asked == null || !q) return;
    setParams(p => {
      const next = new URLSearchParams(p);
      next.delete("q");
      return next;
    }, { replace: true });
  }, [asked, q, setParams]);
  const index = id => items.findIndex(i => i.id === id);
  const chosen = sel.selectedItems;
  const chosenPeople = chosen.filter(i => i.person).map(i => i.person);
  const chosenAccounts = chosen.filter(i => i.account).map(i => i.account);
  const canMerge = chosen.length > 0 && !(chosenPeople.length === 1 && chosenAccounts.length === 0);
  const canEach = chosenAccounts.length > 0 && !chosenPeople.length;
  // What the name dialog is about: one card's account (its Make a person
  // button), else the selection.
  // Make a person of one account: the other accounts linked to nobody with
  // its display name are offered with it, ticked (#294).
  const mergePeopleList = merge?.account ? [] : chosenPeople;
  const unlinkedAll = useMemo(() => (data || []).filter(a => !a.person && a.id != null), [data]);
  const makeAlso = useMemo(() => (merge?.account ? sameNamed(merge.account, unlinkedAll) : []), [merge?.account, unlinkedAll]);
  const mergeAccounts = merge?.account
    ? [merge.account, ...makeAlso.filter(a => merge.also?.includes(accountKey(a)))] : chosenAccounts;
  // The merge's Don't sync warning holds for the set it was given for: a
  // person or account added or dropped since, and it is asked again.
  const mergeKey = mergeSet(mergePeopleList, mergeAccounts);
  const stopping = mergeStopping(merge, mergeKey);

  function reload() { setVersion(v => v + 1); }
  // New person's "Also link" choices, for the name typed.
  const alsoFound = useMemo(() => (adding ? alsoLink(adding.name, unlinkedAll) : []), [adding, unlinkedAll]);
  // Don't sync changed: the cards, and the sources marked Not synced.
  const sourcesReload = sources.reload;
  const onNoSync = useCallback(() => { setVersion(v => v + 1); sourcesReload(); }, [sourcesReload]);

  // Sources by the card that shows them: a person's (theirs or their
  // accounts'), else an unlinked account's. The rest (no posts yet, no
  // person) are listed on their own, and so is one that needs a look (a
  // new name to accept or dismiss, a failed sync): its card has one small
  // mark, its row here the details and the fixes (#235).
  const sourceList = useMemo(() => sources.data?.sources || [], [sources.data]);
  const cardSources = useMemo(() => {
    const m = new Map();
    for (const src of sourceList) {
      const k = src.person ? `person:${src.person.id}` : src.account ? `account:${accountKey(src.account)}` : null;
      if (k) m.set(k, [...(m.get(k) || []), src]);
    }
    return m;
  }, [sourceList]);
  const shownAccounts = useMemo(() => new Set((data || []).map(accountKey)), [data]);
  const onItsOwn = src => !src.person && !(src.account && shownAccounts.has(accountKey(src.account)));
  const looks = src => !src.no_sync && !src.profile_only && lookReasons([src]).length > 0;
  const loose = sourceList.filter(src => src.health?.rename || looks(src) || onItsOwn(src));
  const syncOf = k => cardSync(cardSources.get(k), sources.jobOf);
  // The Sources fold: as left (this browser), open while a source is
  // being typed or one is asked for (?source=).
  const attention = loose.filter(src => src.health?.rename || looks(src)).length;
  const suggestCount = (sources.data?.suggestions?.length || 0) + (suggestApi.data?.suggestions?.length || 0);
  const [manageOpen, setManageOpenState] = useState(() => { try { return localStorage.getItem(MANAGE_KEY) === "1"; } catch { return false; } });
  function setManageOpen(v) {
    setManageOpenState(v);
    try { localStorage.setItem(MANAGE_KEY, v ? "1" : "0"); } catch { /* this visit only */ }
  }
  // Where the source asked for is shown: its card, else (a new name to
  // answer, or no card) its own row.
  const flashSource = flash == null ? null : sourceList.find(src => src.id === flash);
  // ?look=1 (a card's warning, #294): its row in Sources, not its card.
  const lookAsked = params.get("look") === "1";
  const flashKey = !flashSource ? null
    : flashSource.health?.rename || onItsOwn(flashSource) || lookAsked ? `source:${flashSource.id}`
    : flashSource.person ? `person:${flashSource.person.id}`
    : flashSource.account ? `account:${accountKey(flashSource.account)}` : null;
  const manageShown = manageOpen || newSource || flashKey?.startsWith("source:") || params.get("sources") === "custom";
  // Every source, the ones above first, with "Show all"; Add source's
  // field once asked for (or while something is typed in it).
  const [allSources, setAllSources] = useState(false);
  // Settings → Presets links here for a platform's Custom sources
  // (?sources=custom&platform=…&tool=…, #268): the fold opens on them
  // alone, with a chip to go back to the usual list.
  const customOf = params.get("sources") === "custom"
    ? { platform: params.get("platform") || null, tool: params.get("tool") || null } : null;
  const customList = customOf ? sourceList.filter(src => src.custom
    && (!customOf.platform || src.platform === customOf.platform) && (!customOf.tool || src.tool === customOf.tool)) : null;
  function clearCustom() {
    setParams(prev => {
      const out = new URLSearchParams(prev);
      for (const k of ["sources", "platform", "tool"]) out.delete(k);
      return out;
    }, { replace: true });
  }
  const listed = customList || (allSources ? [...loose, ...sourceList.filter(src => !loose.includes(src))] : loose);
  const [addOpen, setAddOpen] = useState(false);
  const addShown = addOpen || newSource;

  async function addSuggested(list) {
    setBusy(true);
    let added = 0, failed = null;
    try {
      for (const s of list) {
        const r = await createSource(suggestionBody(s));
        if (r?.ok) added++;
        else failed = failed || `@${s.target}: ${r?.error || "could not add"}`;
      }
    } catch (err) {
      failed = err.message;
    } finally {
      setBusy(false);
      sources.reload();
    }
    if (added) toast(`${added} source${added === 1 ? "" : "s"} added.`);
    if (failed) toast(failed, "err");
    return !failed;
  }

  function askMerge() {
    const name = chosenPeople[0]?.name || freeName(suggestName(chosenAccounts) || "New person", peopleAll);
    setMerge({ name, error: null });
  }

  // One card's account as a person of its own. The page stays: the next
  // card to go through is still there.
  function askMake(a) {
    setMerge({ name: freeName(suggestName([a]) || "New person", peopleAll), error: null, account: a,
      also: sameNamed(a, unlinkedAll).map(accountKey) });
  }

  async function runMerge() {
    const name = merge.name.trim();
    const accounts = mergeAccounts.map(accountRef);
    setBusy(true);
    try {
      if (merge.account) {
        const r = await createPerson(name, accounts);
        if (!r?.ok) { setMerge(m => ({ ...m, error: r?.error || "Could not create them." })); return; }
        setMerge(null);
        toast(accounts.length > 1 ? `${r.person.name} made, with ${plural(accounts.length, "account")}.`
          : `@${merge.account.handle || merge.account.id} is now a person: ${r.person.name}.`);
        reload();
        return;
      }
      const r = chosenPeople.length
        ? await mergePeople(chosenPeople.map(p => p.id), { name, accounts, confirm: stopping > 0 })
        : await createPerson(name, accounts);
      // One of them is set to Don't sync: the one kept will be, so their
      // sources that sync now would stop. Said in the dialog; Merge again goes on.
      if (r?.confirm && !stopping) { setMerge(m => ({ ...m, stopping: r.sources, stoppingFor: mergeKey, error: null })); return; }
      if (!r?.ok) { setMerge(m => ({ ...m, error: r?.error || "Could not merge." })); return; }
      setMerge(null);
      sel.exit();
      navigate(personPath(r.person.id));
    } catch (err) {
      setMerge(m => ({ ...m, error: err.message }));
    } finally {
      setBusy(false);
    }
  }

  // "One person each": a person per selected account, named from it. A
  // name taken already, or by one made earlier in the run, gets " 2"…
  async function runEach() {
    const taken = [...peopleAll];
    let made = 0, failed = null;
    setBusy(true);
    try {
      for (const a of chosenAccounts) {
        const r = await createPerson(freeName(suggestName([a]) || "New person", taken), [accountRef(a)]);
        if (r?.ok) { made++; taken.push(r.person); }
        else failed = failed || `@${a.handle || a.id}: ${r?.error || "could not create them"}`;
      }
    } catch (err) {
      failed = err.message;
    } finally {
      setBusy(false);
    }
    setEach(null);
    sel.exit();
    reload();
    if (made) toast(`${plural(made, "person", "people")} made.`);
    if (failed) toast(failed, "err");
  }

  // A person by hand: a name and the profile links to sync, before anything is downloaded.
  async function runAdd() {
    const profiles = adding.links.split(/\s+/).filter(Boolean);
    const accounts = alsoFound.filter(a => adding.also.includes(accountKey(a))).map(accountRef);
    setBusy(true);
    try {
      const r = await createPerson(adding.name.trim(), accounts, profiles.length ? profiles : undefined);
      if (!r?.ok) { setAdding(a => ({ ...a, error: r?.error || "Could not add." })); return; }
      setAdding(null);
      sources.reload();
      navigate(personPath(r.person.id));
    } catch (err) {
      setAdding(a => ({ ...a, error: err.message }));
    } finally {
      setBusy(false);
    }
  }

  async function linkSuggestion(s) {
    const add = s.accounts.filter(a => !a.person).map(accountRef);
    setBusy(true);
    try {
      const r = s.person
        ? await linkAccounts(s.person.id, { add })
        : await createPerson(freeName(suggestName(s.accounts), peopleAll), s.accounts.map(accountRef));
      if (!r?.ok) { toast(r?.error || "Could not link.", "err"); return; }
      const name = r.person?.name || s.person?.name;
      toast(`Linked ${s.accounts.length} accounts as ${name}.`);
      reload();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }

  async function linkTo(a, p) {
    setBusy(true);
    try {
      const r = await linkAccounts(p.id, { add: [accountRef(a)] });
      if (!r?.ok) { toast(r?.error || "Could not link.", "err"); return; }
      toast(`@${a.handle || a.id} linked to ${p.name}.`);
      reload();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }
  async function dismiss(s) {
    setBusy(true);
    try {
      const r = await dismissSuggestion(s.id);
      if (!r?.ok) { toast(r?.error || "Could not dismiss.", "err"); return; }
      reload();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }

  const error = authorsApi.error || peopleApi.error;
  const loading = !data || !peopleApi.data;
  const empty = !people.length && !unlinked.length;

  // Once the sources and the cards are in: scroll to it, light it, then
  // drop ?source= so the same notification can point at it again.
  const ready = !!sources.data && !loading;
  const flashPerson = flashKey ? people.findIndex(p => `person:${p.id}` === flashKey) : -1;
  const flashAccount = flashKey ? unlinked.findIndex(a => a.id != null && `account:${accountKey(a)}` === flashKey) : -1;
  const scrollPeople = winPeople.scrollTo, scrollAccounts = winAccounts.scrollTo;
  useEffect(() => {
    if (flash == null || !ready) return undefined;
    // A card may not be rendered yet (a windowed grid): its grid brings it.
    if (flashPerson >= 0) scrollPeople(flashPerson);
    else if (flashAccount >= 0) scrollAccounts(flashAccount);
    else if (flashKey) document.querySelector(".source-row.is-flash")?.scrollIntoView({ block: "center", behavior: "smooth" });
    if (!flashKey) toast("That source is not there any more.", "err");
    const t = setTimeout(() => {
      setFlash(null);
      setParams(p => {
        const next = new URLSearchParams(p);
        for (const k of ["source", "look", "q", ...Object.keys(NO_FILTERS)]) next.delete(k);
        return next;
      }, { replace: true });
    }, flashKey ? 2400 : 0);
    return () => clearTimeout(t);
  }, [flash, flashKey, flashPerson, flashAccount, scrollPeople, scrollAccounts, ready, setParams, toast]);

  return (
    <PageFrame>
      <PageHeader
        title="Creators"
        sub={data && peopleApi.data
          ? [peopleAll.length > 0 && plural(peopleAll.length, "person", "people"), plural(data.length, "account"), plural(total, "post")]
              .filter(Boolean).join(" · ")
          : "…"}
        actions={<>
          {!sel.active && (
            <button type="button" className="btn-secondary" onClick={() => setAdding({ name: "", links: "", also: [], error: null })}
                    title="A person and their profile links, before anything is downloaded">
              <Icon name="plus" size={14} /> New person
            </button>
          )}
          {data?.length > 1 && (
            <button
              type="button"
              className={`btn-secondary select-toggle${sel.active ? " is-on" : ""}`}
              aria-pressed={sel.active}
              onClick={() => (sel.active ? sel.exit() : sel.enter())}
              title={sel.active ? "Leave select mode (Esc)" : "Select people and accounts to merge"}
            >
              <Icon name={sel.active ? "close" : "check"} size={14} />
              {sel.active ? "Done" : "Select"}
            </button>
          )}
        </>}
      />
      <div className="card">

        {peopleApi.data && <AttributeFilters people={peopleAll} accounts={data || []} value={attrs} onChange={changeAttrs} />}

        {error && !data ? (
          <div className="empty">Could not load creators: {error.message}</div>
        ) : loading ? (
          <div className="empty">Loading…</div>
        ) : empty && searching ? (
          <CreatorSearch query={q} refreshKey={key} found={0} onClear={clearSearch} />
        ) : empty ? (
          <div className="empty">{filtering ? "No person or account matches." : "No creators yet. They appear once posts are indexed."}</div>
        ) : (
          <>
            {people.length > 0 && (
              <>
                <div className="creators-people-head">
                  <h3 className="card-title creators-section">People <span className="page-count">{fmtInt(people.length)}</span></h3>
                  <label className="filter creators-sort">
                    <span>Sort</span>
                    <select className="sort-select" aria-label="Sort people" value={sort} onChange={e => changeSort(e.target.value)}>
                      <option value="name">Name</option>
                      <option value="rating">Rating</option>
                    </select>
                  </label>
                  <div className="links-tabs creators-view" role="group" aria-label="Show people as">
                    {VIEWS.map(([v, label]) => (
                      <button key={v} type="button" className={`links-tab${view === v ? " is-on" : ""}`} aria-pressed={view === v}
                              onClick={() => changeView(v)}>
                        <Icon name={v === "portraits" ? "portraits" : "rows"} size={14} />{label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className={`creator-grid${portraits ? " is-portraits" : ""}${winPeople.settled ? " is-settled" : ""}`}
                     ref={winPeople.listRef} {...winPeople.focusProps}>
                  {winPeople.render(i => { const p = people[i]; return (
                    <PersonCard
                      key={p.id}
                      person={p}
                      index={i}
                      settled={winPeople.settled}
                      portrait={portraits}
                      selectMode={sel.active}
                      selected={sel.isSelected(`person:${p.id}`)}
                      onToggle={shift => sel.toggle(index(`person:${p.id}`), shift)}
                      sync={syncOf(`person:${p.id}`)}
                      onSync={sources.sync}
                      fresh={fresh.get(`person:${p.id}`)}
                      onSeen={() => markCardSeen(fresh.get(`person:${p.id}`), { person: p.id }, p.name)}
                      muted={mutedSet && mutedSet.has(`person:${p.id}`)}
                      onMuted={onMuted}
                      onNoSync={onNoSync}
                      flash={flashKey === `person:${p.id}`}
                      colors={colors}
                    />
                  ); }, (height, key) => <Gap key={key} height={height} />)}
                </div>
              </>
            )}
            {unlinked.length > 0 && (
              <>
                {people.length > 0 && (
                  <h3 className="card-title creators-section">Accounts <span className="page-count">{fmtInt(unlinked.length)} not linked</span></h3>
                )}
                <div className={`creator-grid${winAccounts.settled ? " is-settled" : ""}`} ref={winAccounts.listRef} {...winAccounts.focusProps}>
                  {winAccounts.render(i => { const a = unlinked[i]; return (
                    <AccountCard
                      key={`${a.platform}:${a.id ?? a.handle}`}
                      account={a}
                      index={i}
                      settled={winAccounts.settled}
                      query={filter}
                      selectMode={sel.active}
                      selected={sel.isSelected(`account:${accountKey(a)}`)}
                      onToggle={shift => sel.toggle(index(`account:${accountKey(a)}`), shift)}
                      sync={a.id != null ? syncOf(`account:${accountKey(a)}`) : null}
                      onSync={sources.sync}
                      onEdit={setEditing}
                      onMake={() => askMake(a)}
                      fresh={a.id != null ? fresh.get(`account:${accountKey(a)}`) : null}
                      onSeen={() => markCardSeen(fresh.get(`account:${accountKey(a)}`), { account: accountRef(a) },
                                                 `@${a.handle || a.id}`)}
                      muted={mutedSet && mutedSet.has(`account:${accountKey(a)}`)}
                      onMuted={onMuted}
                      onNoSync={onNoSync}
                      flash={a.id != null && flashKey === `account:${accountKey(a)}`}
                      named={a.id != null ? namedPerson(a) : null}
                      onLinkTo={linkTo}
                      busy={busy}
                    />
                  ); }, (height, key) => <Gap key={key} height={height} />)}
                </div>
              </>
            )}
            {searching && <CreatorSearch query={q} refreshKey={key} found={people.length + unlinked.length} />}
          </>
        )}

        {/* Sources and suggestions fold under one line (#ui-declutter), below
            the people and accounts (#259): upkeep comes after the creators.
            The line says what waits inside. Hidden, not gone, while
            searching, filtering or selecting: a source being typed stays. */}
        <section className={`creators-manage${manageShown ? " is-open" : ""}`} aria-label="Sources and suggestions"
                 hidden={sel.active || filtering}>
          <div className="creators-manage-bar">
            <button type="button" className="creators-manage-btn" aria-expanded={manageShown}
                    aria-controls="creators-manage-body" onClick={() => setManageOpen(!manageShown)}>
              <Icon name="chevDown" size={14} className="creators-manage-chev" />
              <span className="creators-manage-title">Sources</span>
              <span className="creators-manage-sum">
                {plural(sourceList.length, "source")}
                {attention > 0 && <span className="warn-text"> · {fmtInt(attention)} need{attention === 1 ? "s" : ""} a look</span>}
                {suggestCount > 0 && <span className="ok-text"> · {plural(suggestCount, "suggestion")}</span>}
              </span>
            </button>
            <SyncAllBar count={sourceList.filter(src => !src.no_sync && !src.profile_only).length} syncAll={syncAll} />
          </div>
          <div className="creators-manage-body" id="creators-manage-body" hidden={!manageShown}>
            <div className="sources-panel">
              {/* What the list shows: the sources that need a look or have no
                  card; the others are on their cards, "Show all" lists them
                  here too. Add source is a second step, not a field in the way. */}
              <div className="sources-panel-head">
                {customList ? (
                  <span className="source-filter-chip" data-testid="custom-sources-filter">
                    {customOf.platform && <PlatformIcon platform={customOf.platform} size={13} />}
                    {customOf.platform ? platformLabel(customOf.platform) : "All platforms"}
                    {customOf.tool && <span className="dim"> · {customOf.tool}</span>}
                    {" · custom settings · "}{plural(customList.length, "account")}
                    <button type="button" className="tag-chip-x" aria-label="Show every source" title="Show every source"
                            onClick={clearCustom}><Icon name="close" size={12} /></button>
                  </span>
                ) : (
                <span className="page-count">
                  {!sourceList.length ? null : listed.length < sourceList.length && !allSources
                    ? [attention > 0 && `${fmtInt(attention)} need${attention === 1 ? "s" : ""} a look`,
                       loose.length > attention && `${fmtInt(loose.length - attention)} without a card`]
                        .filter(Boolean).join(" · ") || "All on their cards"
                    : plural(sourceList.length, "source")}
                </span>
                )}
                <div className="page-head-spacer" />
                {!customList && sourceList.length > loose.length && (
                  <button type="button" className="btn-ghost" aria-pressed={allSources} onClick={() => setAllSources(a => !a)}>
                    {allSources ? "Show fewer" : `Show all ${fmtInt(sourceList.length)}`}
                  </button>
                )}
                {!addShown && (
                  <button type="button" className="btn-ghost" onClick={() => setAddOpen(true)}
                          title="A profile link or an Instagram name, synced without a person (New person adds one with theirs)">
                    <Icon name="plus" size={13} /> Add source
                  </button>
                )}
              </div>
              {paused && sourceList.length > 0 && (
                <p className="sources-paused" role="status">
                  <Icon name="clock" size={13} />
                  <span>Schedules are paused: no source syncs on its own.</span>
                  <button type="button" className="btn-link" disabled={busy} onClick={resumeSchedules}
                          title="Turn off Settings → Sync → Pause all schedules">Resume</button>
                </p>
              )}
              {addShown && <AddSource onAdded={sources.reload} onDirty={setNewSource} />}
              {listed.length > 0 && (
                <ul className="source-list">
                  {listed.map(src => (
                    // Linked to a person: it leaves this list for their card, which the cards' reload shows.
                    <SourceRow key={src.id} source={src} job={sources.jobOf(src)} onSync={sources.sync} onRemove={setRemoving}
                               onSaved={sources.saved} onLinked={onNoSync} flash={flashKey === `source:${src.id}`}
                               pausedApart={paused} />
                  ))}
                </ul>
              )}
            </div>
            <SourceSuggestions
              list={sources.data?.suggestions}
              busy={busy}
              onAdd={s => addSuggested([s])}
              onAddAll={() => setAddAll({ error: null })}
              roots={config?.media_roots}
            />
            <Suggestions data={suggestApi.data} busy={busy} onLink={linkSuggestion} onDismiss={dismiss} />
          </div>
        </section>

        {sel.active && (
          <SelectionBar selection={sel} loaded={items.filter(i => i.id).length}>
            <button type="button" className="btn-secondary" disabled={!canEach || busy} onClick={() => setEach({ error: null })}
                    title={canEach ? "A person for each selected account, named from it" : "Select accounts only"}>
              <Icon name="userPlus" size={14} /> One person each
            </button>
            <button type="button" className="btn-primary" disabled={!canMerge || busy} onClick={askMerge}
                    title={canMerge ? "" : "Select accounts, or two people"}>
              <Icon name={chosen.length === 1 && chosenAccounts.length === 1 ? "userPlus" : "users"} size={14} />
              {chosen.length === 1 && chosenAccounts.length === 1 ? " Make a person" : " Merge into one person"}
            </button>
          </SelectionBar>
        )}

        <RemoveSourceDialog source={removing} onRemove={sources.remove} onClose={() => setRemoving(null)} />
        {editing && <SourcePresetDialog source={editing} onClose={() => setEditing(null)} onSaved={sources.saved} />}

        <ConfirmDialog
          open={!!addAll}
          title={`Add ${fmtInt(sources.data?.suggestions?.length || 0)} sources?`}
          confirmLabel="Add all"
          busy={busy}
          error={addAll?.error}
          onConfirm={async () => {
            if (await addSuggested(sources.data?.suggestions || [])) setAddAll(null);
            else setAddAll({ error: "Some could not be added; see the messages." });
          }}
          onCancel={() => setAddAll(null)}
        >
          Every instaloader folder listed becomes a source, with the profile name shown. Nothing is
          downloaded until you sync; each first sync starts after the newest post already in the folder.
        </ConfirmDialog>

        <ConfirmDialog
          open={!!adding}
          title="New person"
          confirmLabel="Create"
          busy={busy}
          error={adding?.error}
          onConfirm={runAdd}
          onCancel={() => setAdding(null)}
          initialFocus={addRef}
          confirmDisabled={!adding?.name.trim()}
        >
          <p>Each profile link becomes a source of theirs, and the accounts ticked are linked. Nothing is downloaded until you sync them.</p>
          <label className="dialog-field">
            <span>Name</span>
            <input
              ref={addRef}
              type="text"
              className="page-filter"
              maxLength={64}
              value={adding?.name || ""}
              onChange={e => setAdding(a => ({ ...a, name: e.target.value, error: null }))}
              onKeyDown={e => { if (e.key === "Enter" && adding?.name.trim() && !busy) runAdd(); }}
            />
          </label>
          <label className="dialog-field">
            <span>Account links, one per line</span>
            <textarea
              className="person-notes"
              rows={4}
              placeholder={"https://www.instagram.com/…\nhttps://x.com/…\nhttps://www.youtube.com/@…"}
              value={adding?.links || ""}
              onChange={e => setAdding(a => ({ ...a, links: e.target.value, error: null }))}
            />
          </label>
          <AlsoLinkField accounts={alsoFound} chosen={adding?.also || []}
                         onToggle={k => setAdding(x => ({ ...x, error: null, also: toggled(x.also, k) }))} />
        </ConfirmDialog>

        <ConfirmDialog
          open={!!each}
          title={`Make ${plural(chosenAccounts.length, "person", "people")}?`}
          confirmLabel="Create people"
          busy={busy}
          error={each?.error}
          onConfirm={runEach}
          onCancel={() => setEach(null)}
        >
          <p>
            Each selected account becomes a person of its own, named from the account. Posts and files are
            not touched.
          </p>
        </ConfirmDialog>

        <ConfirmDialog
          open={!!merge}
          title={merge?.account ? `Make @${merge.account.handle || merge.account.id} a person`
            : mergePeopleList.length > 1 ? "Merge people" : mergePeopleList.length ? `Add to ${mergePeopleList[0].name}` : "New person"}
          confirmLabel={mergePeopleList.length ? "Merge" : "Create person"}
          busy={busy}
          error={merge?.error}
          onConfirm={runMerge}
          onCancel={() => setMerge(null)}
          initialFocus={nameRef}
          confirmDisabled={!merge?.name.trim()}
        >
          <p>
            {mergePeopleList.length > 1 && `${mergePeopleList.length} people become one; their notes are kept. `}
            {mergeAccounts.length > 0 && `${plural(mergeAccounts.length, "account")} ${mergeAccounts.length === 1 ? "gets" : "get"} linked. `}
            Posts and files are not touched.
          </p>
          {stopping > 0 && (
            <p className="msg merge-nosync" role="status">
              One of them is set to Don&apos;t sync, so the person they become is too: {plural(stopping, "source")}{" "}
              that {stopping === 1 ? "syncs" : "sync"} now will stop syncing (kept, not deleted). Merge again to go on.
            </p>
          )}
          <label className="dialog-field">
            <span>Name</span>
            <input
              ref={nameRef}
              type="text"
              className="page-filter"
              maxLength={64}
              value={merge?.name || ""}
              onChange={e => setMerge(m => ({ ...m, name: e.target.value, error: null }))}
              onKeyDown={e => { if (e.key === "Enter" && merge?.name.trim() && !busy) runMerge(); }}
            />
          </label>
          <AlsoLinkField accounts={makeAlso} chosen={merge?.also || []} legend="Same name, also link"
                         onToggle={k => setMerge(m => ({ ...m, error: null, also: toggled(m.also || [], k) }))} />
        </ConfirmDialog>

        <DiscardDialog open={unsaved.asking} onDiscard={unsaved.discard} onKeep={unsaved.keep}>
          <p>The new source is not added yet.</p>
        </DiscardDialog>
      </div>
    </PageFrame>
  );
}
