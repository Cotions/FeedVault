import { useCallback, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { getAuthors, getConfig, getPeopleAttributes, getPerson, getPosts, getSuggestions, getNew, markSeen, updatePerson,
  deletePerson, getCreatorDuplicateCount } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useScan } from "../lib/scan";
import { useJobs } from "../lib/jobs";
import { useToast } from "../lib/toast";
import { fmtAgo, fmtBytes, fmtInt, plural, postPath } from "../lib/fmt";
import { setBrowse } from "../lib/browse";
import { cleanGender, sameLabels } from "../lib/people";
import Icon from "../components/Icon";
import ConfirmDialog from "../components/ConfirmDialog";
import DiscardDialog from "../components/DiscardDialog";
import ActionMenu from "../components/ActionMenu";
import StateChips from "../components/StateChips";
import { useNoSync } from "../components/NoSync";
import { useMute } from "../lib/useMute";
import { useSources } from "../lib/sources";
import PageHeader from "../components/PageHeader";
import PersonAbout from "../components/PersonAbout";
import PersonAvatar from "../components/PersonAvatar";
import AvatarDialog from "../components/AvatarDialog";
import PersonLinks from "../components/PersonLinks";
import PersonProfiles from "../components/PersonProfiles";
import PostCard from "../components/PostCard";
import { useUnsaved } from "../lib/unsaved";

// Their newest posts on the page: two rows at most (index.css .person-posts-grid).
const STRIP = 12;

/* Their newest posts, as square tiles, with "See all" to the Feed
   filtered to them; their new posts' count and Mark seen beside the
   heading. Nothing when they have no post. While the posts load, as
   many empty tiles hold their place, so nothing under them moves. */
function PersonPosts({ person: p, refreshKey, fresh, busy, onMarkSeen }) {
  const load = useCallback(() => getPosts({ person: p.id, limit: STRIP }), [p.id]);
  const { data, error } = useApi(load, refreshKey);
  if (!p.count) return null;
  const posts = data?.posts;
  const feed = `/?${new URLSearchParams({ person: p.id })}`;
  return (
    <section className="person-section person-posts" aria-label={`${p.name}'s newest posts`}>
      <div className="person-posts-head">
        <h3 className="card-title">Posts <span className="page-count">{fmtInt(p.count)}</span></h3>
        <Link to={feed} className="text-link">See all<Icon name="chevRight" size={12} /></Link>
        {fresh?.count > 0 && (
          <span className="person-new">
            <Link to={`/?${new URLSearchParams({ person: p.id, new: "1" })}`} className="side-badge side-new-inline"
                  title="Their posts indexed since you last marked them seen">
              {fmtInt(fresh.count)} new
            </Link>
            <button type="button" className="btn-secondary" disabled={busy} onClick={() => onMarkSeen(fresh)}
                    title="Their new posts stop being new; everyone else's stay">
              <Icon name="check" size={14} /> Mark seen
            </button>
          </span>
        )}
      </div>
      {error ? <div className="empty">Could not load their posts: {error.message}</div> : (
        <div className="person-posts-grid" aria-busy={!posts} onClick={() => posts && setBrowse(posts, postPath)}>
          {posts ? posts.map((post, i) => <PostCard key={post.id} post={post} index={i} />)
            : Array.from({ length: Math.min(p.count, STRIP) }, (_, i) => <div key={i} className="person-post-skeleton" />)}
        </div>
      )}
    </section>
  );
}

/* One creator: who they are (picture, rating, About), their newest posts,
   their profiles (accounts and sources, one list:
   components/PersonProfiles.jsx), links, downloads and notes. The rest of
   the app scoped to them (Review, Overview, Trash) is in the head's
   ⋯ menu, over Rename, the picture, Mute, Don't sync and Delete person. */
export default function PersonPage() {
  const { id } = useParams();
  const { refreshKey } = useScan();
  const toast = useToast();
  const navigate = useNavigate();
  const load = useCallback(() => getPerson(id), [id]);
  const { data: p, error, reload } = useApi(load, refreshKey);
  const { data: authors } = useApi(getAuthors, refreshKey);
  const suggestApi = useApi(getSuggestions, refreshKey);
  const { data: config } = useApi(getConfig, refreshKey);
  const attrApi = useApi(getPeopleAttributes, refreshKey);
  // Their own duplicates (every kind), counted for the ⋯ menu's Duplicates.
  const loadDups = useCallback(() => getCreatorDuplicateCount({ person: id }), [id]);
  const { data: dupCount } = useApi(loadDups, refreshKey);
  // Their new posts, again whenever the jobs poll's total moves.
  const { newCount, started, refresh } = useJobs();
  const newApi = useApi(getNew, `${refreshKey}:${newCount}`);
  const [busy,     setBusy]     = useState(false);
  const [editName, setEditName] = useState(null);     // the name being typed, null when not renaming
  const [notes,    setNotes]    = useState(null);     // edited notes, null when untouched
  const [about,    setAbout]    = useState({});       // edited aliases, gender, country, labels (absent: untouched)
  const [editing,  setEditing]  = useState(false);    // About is a form, not its summary line
  const [confirm,  setConfirm]  = useState(false);
  const [picture,  setPicture]  = useState(false);    // the picture dialog is open
  const [dlgError, setDlgError] = useState(null);
  const [linkEdits, setLinkEdits] = useState(false);  // a link being edited has changes
  const [newLink,   setNewLink]   = useState(false);  // the new link's form has something typed
  const [newSource, setNewSource] = useState(false);  // the new profile's field has something typed
  const sources = useSources();
  // The head's ⋯ menu: the app scoped to them, Rename, Mute, Don't sync and
  // Delete person. The rename form gives focus back to its button when it closes.
  const moreRef = useRef(null);
  const muted = !!p && !!newApi.data?.muted?.people?.includes(p.id);
  const mute = useMute({ muted, whom: { person: p?.id }, name: p?.name, onDone: () => { newApi.reload(); started(); } });
  const onNoSync = () => { reload(); sources.reload(); suggestApi.reload(); };
  const noSync = useNoSync({ on: !!p?.no_sync, whom: { person: p?.id }, name: p?.name, onDone: onNoSync });
  function endRename() {
    setEditName(null);
    moreRef.current?.focus({ preventScroll: true });
  }

  // What was typed and not saved, asked about before the app leaves the page.
  const notesDirty  = !!p && notes != null && notes !== p.notes;
  const renameDirty = !!p && editName != null && editName !== p.name;
  // What of the About fields changed: the gender as the backend would
  // store it (spaces collapsed, a preset in its case), labels as typed.
  const aboutChanges = !p ? {} : Object.fromEntries([
    about.gender != null && cleanGender(about.gender) !== p.gender && ["gender", about.gender],
    about.country != null && about.country !== p.country && ["country", about.country],
    about.labels != null && !sameLabels(about.labels, p.labels) && ["labels", about.labels],
    about.aliases != null && !sameLabels(about.aliases, p.aliases || []) && ["aliases", about.aliases],
  ].filter(Boolean));
  const aboutDirty = Object.keys(aboutChanges);
  const unsaved = useUnsaved(notesDirty || renameDirty || aboutDirty.length > 0 || linkEdits || newLink || newSource,
    (from, to) => from.pathname === to.pathname);

  async function save(changes, done) {
    setBusy(true);
    try {
      const r = await updatePerson(p.id, changes);
      if (!r?.ok) { toast(r?.error || "Could not save.", "err"); return; }
      done?.();
      reload();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    setDlgError(null);
    try {
      const r = await deletePerson(p.id);
      if (!r?.ok) { setDlgError(r?.error || "Could not delete."); return; }
      toast(`${p.name} deleted; ${r.unlinked} account${r.unlinked === 1 ? "" : "s"} unlinked.`);
      if (p.links?.length) started();                 // their links are Unsorted now: the nav's count
      unsaved.leave(() => navigate("/creators"));
    } catch (err) {
      setDlgError(err.message);
    } finally {
      setBusy(false);
    }
  }

  // Up to the newest one counted: a post indexed since stays new.
  async function markMineSeen(fresh) {
    setBusy(true);
    try {
      const r = await markSeen(fresh.until, { person: p.id });
      if (!r?.ok) { toast(r?.error || "Could not mark them seen.", "err"); return; }
      toast(`${plural(fresh.count, "new post")} of ${p.name} marked seen.`);
      newApi.reload();
      started();                               // the sidebar's count, now
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setBusy(false);
    }
  }

  // Before the person loads, or when they cannot: the same head, with a
  // stand-in title, so nothing jumps when they come.
  const back = <Link to="/creators" className="btn-secondary btn-back"><Icon name="back" size={15} />Creators</Link>;
  if (!p) {
    return (
      <>
        <PageHeader title="Person" back={back} />
        <div className="card">
          <div className="empty">
            {error?.status === 404 ? <>No such person. <Link to="/creators" className="text-link">All creators</Link></>
              : error ? `Could not load: ${error.message}` : "Loading…"}
          </div>
        </div>
      </>
    );
  }

  const scoped = (path, more) => `${path}?${new URLSearchParams({ person: p.id, ...more })}`;
  const notesValue = notes ?? p.notes;
  const fresh = (newApi.data?.by_person || []).find(r => r.id === p.id);

  return (
    <>
      <PageHeader
        title={p.name}
        heading={editName != null && (
          <form className="person-rename" onSubmit={e => { e.preventDefault(); save({ name: editName }, endRename); }}>
            <input
              autoFocus
              type="text"
              className="page-filter"
              aria-label="Name"
              maxLength={64}
              value={editName}
              onChange={e => setEditName(e.target.value)}
              onKeyDown={e => { if (e.key === "Escape") endRename(); }}
            />
            <button type="submit" className="btn-primary" disabled={busy || !editName.trim()}>Save</button>
            <button type="button" className="btn-ghost" onClick={endRename}>Cancel</button>
          </form>
        )}
        sub={`${fmtInt(p.count)} posts · ${fmtBytes(p.bytes)}${p.newest ? ` · newest ${fmtAgo(p.newest)}` : ""}`}
        back={back}
        actions={(
          <ActionMenu label={`More for ${p.name}`} buttonRef={moreRef} items={[
            { label: "Review", icon: "review", to: scoped("/review"), title: "Their posts not reviewed yet" },
            { label: "Re-review", icon: "refresh", to: scoped("/review", { again: "1" }),
              title: "All their posts again, the kept ones too, which stay kept unless you trash them" },
            { label: "Overview", icon: "chart", to: scoped("/storage"), title: "Their numbers, and what their posts take on disk" },
            { label: "Trash", icon: "trash", to: scoped("/trash"), title: "Their trashed posts" },
            { label: dupCount ? `Duplicates (${fmtInt(dupCount)})` : "Duplicates", icon: "copy", to: scoped("/duplicates"),
              title: dupCount ? `${plural(dupCount, "group")} of their own posts, to clear in one go` : "Their own duplicate posts" },
            "separator",
            editName == null && { label: "Rename", icon: "pencil", onSelect: () => setEditName(p.name) },
            { label: p.avatar ? "Change picture" : "Add picture", icon: "image", onSelect: () => setPicture(true) },
            newApi.data && mute,
            noSync.item,
            "separator",
            { label: "Delete person", icon: "trash", danger: true, onSelect: () => { setDlgError(null); setConfirm(true); },
              title: `Their ${plural(p.accounts.length, "account")} ${p.accounts.length === 1 ? "goes" : "go"} back to unlinked; no post or file is touched` },
          ]} />
        )}
      />
      <div className="card person-page">
        {/* Who they are, at the top of the card: in the page's head it
            would move the title off where every page has it (#93). */}
        <div className="person-hero">
          <PersonAvatar person={p} size="hero" />
          <PersonAbout
            person={p}
            attributes={attrApi.data}
            editing={editing}
            onEdit={() => setEditing(true)}
            draft={about}
            onDraft={changes => setAbout(a => ({ ...a, ...changes }))}
            dirty={aboutDirty.length > 0}
            busy={busy}
            onSave={() => save(aboutChanges, () => { setAbout({}); setEditing(false); attrApi.reload(); })}
            onCancel={() => { setAbout({}); setEditing(false); }}
            onRate={rating => save({ rating })}
          />
          {/* What the ⋯ menu's switches are set to. */}
          <div className="person-state">
            <StateChips name={p.name} muted={muted} noSync={!!p.no_sync}
                        noSyncTitle={`${p.name} is set to Don't sync: nothing of theirs is downloaded. Sync again from the ⋯ menu at the top`} />
          </div>
        </div>

        <PersonPosts person={p} refreshKey={refreshKey} fresh={fresh} busy={busy} onMarkSeen={markMineSeen} />

        <PersonProfiles
          person={p}
          sources={sources}
          authors={authors}
          suggestApi={suggestApi}
          bioImport={config?.bio_import === true}
          onChanged={reload}
          onNoSync={onNoSync}
          onDirty={setNewSource}
          onImported={() => { reload(); refresh(); }}   // their Links block, and the nav's counts
        />

        <PersonLinks person={p} onChanged={reload} onDirty={setLinkEdits} onAddDirty={setNewLink} />

        <section className="person-section">
          <h3 className="card-title">Notes</h3>
          <textarea
            className="person-notes"
            aria-label="Notes"
            rows={4}
            maxLength={5000}
            placeholder="Anything worth remembering about them."
            value={notesValue}
            onChange={e => setNotes(e.target.value)}
            // The whole box in sight, ring included, when Tab lands on it at
            // the bottom of the window: the browser only brings its caret in.
            onFocus={e => e.target.scrollIntoView({ block: "nearest" })}
          />
          {notesDirty && (
            <div className="person-notes-actions">
              <button type="button" className="btn-primary" disabled={busy} onClick={() => save({ notes }, () => setNotes(null))}>Save notes</button>
              <button type="button" className="btn-ghost" disabled={busy} onClick={() => setNotes(null)}>Discard</button>
            </div>
          )}
        </section>

        <DiscardDialog open={unsaved.asking} onDiscard={unsaved.discard} onKeep={unsaved.keep}>
          <p>
            Not saved for {p.name}:{" "}
            {[notesDirty && "the notes", renameDirty && "the new name",
              ...aboutDirty.map(k => `the ${k}`), linkEdits && "the changes to a link",
              newLink && "the new link", newSource && "the new profile"].filter(Boolean).join(", ")}.
          </p>
        </DiscardDialog>

        {picture && <AvatarDialog person={p} onChanged={reload} onClose={() => setPicture(false)} />}

        {noSync.dialog}

        <ConfirmDialog
          open={confirm}
          title={`Delete ${p.name}?`}
          confirmLabel="Delete person"
          danger
          busy={busy}
          error={dlgError}
          onConfirm={remove}
          onCancel={() => setConfirm(false)}
        >
          Their {plural(p.accounts.length, "account")} {p.accounts.length === 1 ? "goes" : "go"} back to unlinked.
          No post or file is touched.
        </ConfirmDialog>
      </div>
    </>
  );
}
