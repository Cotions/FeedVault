import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { cancelJob, getJobLog, getSources } from "../lib/api";
import { useJobs, ENDED, SAVE_KINDS, SLIM_KIND, jobDuration, jobExitTitle, shownParams } from "../lib/jobs";
import { SYNC_KINDS, sourceHandle } from "../lib/sources";
import { useApi } from "../lib/useApi";
import { fmtAgo, fmtFullDate, fmtIn, fmtStamp } from "../lib/fmt";
import Icon from "../components/Icon";
import PlatformIcon from "../components/PlatformIcon";
import ConfirmDialog from "../components/ConfirmDialog";
import PageHeader from "../components/PageHeader";
import PageFrame from "../components/PageFrame";
import { useKeepFocus } from "../lib/layout";

const LOG_POLL_MS = 1000;
const LOG_KEPT    = 5000;          // lines kept on screen, as many as the backend keeps

/* One job's output: polled every second while the job is queued or running
   and the tab is visible, read once when it has ended. Mounted with
   key={job.id}, so a new job starts from an empty log. */
export function JobLog({ jobId }) {
  const [lines, setLines] = useState([]);
  const [gap,   setGap]   = useState(false);   // the backend dropped lines we never read
  const [error, setError] = useState(null);
  const boxRef   = useRef(null);
  const stickRef = useRef(true);              // follow the end unless the user scrolled up

  useEffect(() => {
    let alive = true, timer = null, busy = false, after = 0, ended = false;
    async function tick() {
      timer = null;
      busy = true;
      try {
        const r = await getJobLog(jobId, after);
        if (!alive) return;
        setError(null);
        if (r.first > after + 1) setGap(true);
        if (r.lines.length) {
          setLines(ls => [...ls, ...r.lines].slice(-LOG_KEPT));
          after = r.next;
        }
        ended = ENDED.has(r.state) && !r.more;
        if (r.more) { busy = false; schedule(0); return; }
      } catch (e) {
        if (!alive) return;
        setError(e.message);
      }
      busy = false;
      if (!ended) schedule(LOG_POLL_MS);
    }
    function schedule(ms) {
      if (alive && !document.hidden) timer = setTimeout(tick, ms);
    }
    function onVisibility() {
      if (!document.hidden && !timer && !busy && !ended) tick();
    }
    tick();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      alive = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [jobId]);

  useLayoutEffect(() => {
    const box = boxRef.current;
    if (box && stickRef.current) box.scrollTop = box.scrollHeight;
  }, [lines]);

  function onScroll() {
    const box = boxRef.current;
    stickRef.current = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
  }

  return (
    <>
      {error && <div className="msg err" role="alert">Could not read the log: {error}</div>}
      <pre ref={boxRef} className="job-log" onScroll={onScroll} tabIndex={0} aria-label="Job output">
        {gap && <span className="job-log-gap">… earlier lines dropped …{"\n"}</span>}
        {lines.length === 0 ? (
          <span className="dim">No output yet.</span>
        ) : lines.map(l => (
          <span key={l.n} className={l.text.startsWith("[feedvault]") ? "job-log-own" : undefined}>{l.text}{"\n"}</span>
        ))}
      </pre>
    </>
  );
}

/* The state, its exit code in the title once it has ended. */
function StateChip({ job }) {
  return (
    <span className={`chip job-state job-state-${job.state}`} title={jobExitTitle(job) ?? undefined}>{job.state}</span>
  );
}

// The page's sources by id: a sync job is named after its account.
const SourcesById = createContext(null);

function JobTitle({ job }) {
  // A source sync names its account the same way for every tool, the
  // platform's icon and @handle (#267); its label is the fallback (a source
  // since removed). A save's label names its post.
  const byId = useContext(SourcesById);
  const source = SYNC_KINDS.has(job.kind) ? byId?.get(String(job.params?.source)) : null;
  const handle = source && sourceHandle(source);
  const params = job.params?.source || SAVE_KINDS.has(job.kind) ? [] : shownParams(job);
  return (
    <span className="job-title">
      <span className="dim mono">#{job.id}</span>{" "}
      {handle ? (
        <span className="job-account" title={job.label}>Sync <PlatformIcon platform={source.platform} size={13} />{handle}</span>
      ) : job.label}
      {params.length > 0 && <span className="job-params mono"> {params.join(" · ")}</span>}
    </span>
  );
}

/* Cancel… on a job, asked first: the Jobs page's rows and the Scripts
   page's log (#139). ``job``: the job to cancel, null while shut. */
export function CancelJobDialog({ job, onClose }) {
  const [busy,  setBusy]  = useState(false);
  const [error, setError] = useState(null);
  const [asked, setAsked] = useState(job);
  if (job !== asked) { setAsked(job); setError(null); }

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const r = await cancelJob(job.id);
      if (!r?.ok) { setError(r?.error || "Could not cancel the job."); return; }
      onClose();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfirmDialog
      open={!!job}
      danger
      busy={busy}
      error={error}
      title="Cancel this job?"
      confirmLabel="Cancel job"
      cancelLabel="Keep it"
      onConfirm={run}
      onCancel={onClose}
    >
      {job && (
        <p>
          <strong>{job.label}</strong> (#{job.id}) {job.state !== "running" ? "leaves the queue without running."
            : job.kind === SLIM_KIND ? "stops after the file it is on. Every file is either done or as it was; start it again to do the rest."
            : "is stopped: the tool and everything it started get SIGTERM, then SIGKILL after 10 seconds. Files it already wrote stay, so a later run can resume."}
        </p>
      )}
    </ConfirmDialog>
  );
}

export default function Jobs() {
  const { list } = useJobs();
  const sources = useApi(getSources);
  const byId = useMemo(() => new Map((sources.data?.sources || []).map(s => [String(s.id), s])), [sources.data]);
  const [picked,   setPicked]   = useState(null);   // a job clicked in the history
  const [closed,   setClosed]   = useState(null);   // the log closed by the user, not shown again
  const [confirm,  setConfirm]  = useState(null);   // job to cancel
  const listRef   = useRef(null);
  const historyRef = useRef(null);

  // A job that ends (or is cancelled) takes its row away, with its Cancel…
  // and Show log; Show log and the log's Close go once clicked. Focus that
  // was on one would fall onto <body> (#136): it goes to the list of jobs
  // instead, or to the history once nothing runs (the list's card goes).
  const { onFocus, onBlur } = useKeepFocus(() => listRef.current || historyRef.current);

  const jobs    = list?.jobs || [];
  const running = jobs.filter(j => j.state === "running");
  const queued  = jobs.filter(j => j.state === "queued").reverse();    // next to run first
  const history = jobs.filter(j => ENDED.has(j.state));

  // Without a pick, the log follows the newest running job, and keeps
  // showing it once it has ended.
  const autoId = running[0]?.id ?? null;
  const [lastAuto, setLastAuto] = useState(autoId);
  if (autoId !== null && autoId !== lastAuto) setLastAuto(autoId);
  const shownId = picked ?? lastAuto;
  const shown = shownId === closed ? null : jobs.find(j => j.id === shownId) || null;
  function pick(id) { setPicked(id); setClosed(null); }

  function activeRow(j) {
    return (
      <li key={j.id} className="job-row">
        <StateChip job={j} />
        {j.state === "running" && <Icon name="refresh" size={13} className="spin job-spin" />}
        <JobTitle job={j} />
        <code className="job-argv" title={j.argv.join(" ")}>{j.argv.join(" ")}</code>
        <span className="dim mono job-when"
              title={j.state !== "running" && j.waits_until ? `Starts at ${fmtFullDate(j.waits_until)}` : fmtFullDate(j.started_at ?? j.created_at)}>
          {j.state === "running" ? `started ${fmtAgo(j.started_at)}`
            : j.waits_until ? `pausing between downloads, starts ${fmtIn(j.waits_until)}`
            : `queued ${fmtAgo(j.created_at)}`}
        </span>
        {j.id !== shown?.id && (
          <button type="button" className="btn-ghost" onClick={() => pick(j.id)}>Show log</button>
        )}
        <button type="button" className="btn-danger-soft job-cancel" onClick={() => setConfirm(j)}>
          <Icon name="close" size={13} />Cancel…
        </button>
      </li>
    );
  }

  return (
    <SourcesById.Provider value={byId}>
    <PageFrame className="jobs-page" onFocus={onFocus} onBlur={onBlur}>
      <PageHeader title="Jobs" sub={!list ? "…" : running.length + queued.length === 0 ? "Nothing running"
        : `${list.running} running · ${list.queued} queued`} />
      {/* Idle: no card at all, the header says so (#267). */}
      {running.length + queued.length > 0 && (
        <div className="card" ref={listRef} tabIndex={-1} role="region" aria-label="Running and queued jobs">
          <ul className="job-list">
            {running.map(activeRow)}
            {queued.map(activeRow)}
          </ul>
        </div>
      )}

      {shown && (
        <div className="card">
          <div className="job-log-head">
            <div className="card-title">Log</div>
            <JobTitle job={shown} />
            <StateChip job={shown} />
            <div className="page-head-spacer" />
            {ENDED.has(shown.state) && shown.message && (
              <span className={`job-message${shown.state === "failed" ? " is-err" : ""}`}>{shown.message}</span>
            )}
            <button type="button" className="del-btn" onClick={() => { setClosed(shown.id); setPicked(null); }} aria-label="Close the log" title="Close">
              <Icon name="close" size={14} />
            </button>
          </div>
          <JobLog key={shown.id} jobId={shown.id} />
        </div>
      )}

      <div className="card" ref={historyRef} tabIndex={-1} role="region" aria-label="Job history">
        <div className="card-title">History</div>
        {history.length === 0 ? (
          <div className="empty">
            {!list ? "Loading…" : <>
              No job has run yet. Jobs appear when you sync: <Link to="/creators" className="text-link">Creators → Sources</Link>,
              or a person's ⋯ → Sync.
            </>}
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table job-table card-table" role="table">
              <thead role="rowgroup">
                <tr role="row">
                  <th scope="col" role="columnheader">State</th>
                  <th scope="col" role="columnheader">Job</th>
                  <th scope="col" role="columnheader" className="num">Started</th>
                  <th scope="col" role="columnheader">Result</th>
                </tr>
              </thead>
              <tbody role="rowgroup">
                {history.map((j, i) => (
                  <tr
                    key={j.id}
                    role="row"
                    className={j.id === shown?.id ? "is-selected" : undefined}
                    style={{ animationDelay: `${Math.min(i, 30) * 20}ms` }}
                    onClick={() => pick(j.id)}
                  >
                    <td role="cell" data-label="State"><StateChip job={j} /></td>
                    <td role="cell" className="cell-main" data-label="Job">
                      <button type="button" className="btn-link" onClick={e => { e.stopPropagation(); pick(j.id); }} title="Show its log">
                        <JobTitle job={j} />
                      </button>
                    </td>
                    <td role="cell" className="num" data-label="Started"
                        title={fmtFullDate(j.started_at ?? j.created_at) + (jobDuration(j) ? `, took ${jobDuration(j)}` : "")}>
                      {fmtStamp(j.started_at ?? j.created_at)}
                    </td>
                    <td role="cell" className={j.state === "failed" ? "job-message is-err" : "job-message"} data-label="Result">{j.message || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <CancelJobDialog job={confirm} onClose={() => setConfirm(null)} />
    </PageFrame>
    </SourcesById.Provider>
  );
}
