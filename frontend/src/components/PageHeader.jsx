import HelpTip from "./HelpTip";

// The head every page opens on (#93): its title, an optional count or
// subtitle, and its page-level actions, above the page's cards and flush
// with the main column. A back link goes first among the actions, never
// before the title, so the title starts at the same place on every page.
// A long title wraps (.page-title), never cut off. ``heading`` replaces
// the title while it is edited (a rename form); ``sub`` is a string (shown as the page's count) or the spans to show.
// ``help``: the page's explanation, behind a "?" next to the title (#258).
export default function PageHeader({ title, sub, back, actions, heading, className, help }) {
  const subNode = sub == null || sub === false ? null
    : typeof sub === "object" ? sub : <span className="page-count">{sub}</span>;
  return (
    <div className={className ? `page-head ${className}` : "page-head"}>
      <div className="page-head-text">
        {heading || <h2 className="page-title">{title}</h2>}
        {help && !heading && <HelpTip text={help} />}
        {subNode}
      </div>
      {(back || actions) && <div className="page-head-actions">{back}{actions}</div>}
    </div>
  );
}
