import { Link } from "react-router-dom";

/* The row of big numbers that opens Stats and Storage. Each cell is
   { num, label, warn?, to?, title?, text? }; a `to` makes it a link, `text`
   sets a word (a date) smaller than a number. ``className`` adds to the
   row's (the person page's strip, .person-stats). */
export default function StatsHero({ cells, className }) {
  return (
    <div className={className ? `stats-hero ${className}` : "stats-hero"}>
      {cells.map((h, i) => {
        const body = (
          <>
            <span className={`stats-hero-num${h.warn ? " is-warn" : ""}${h.text ? " is-text" : ""}`}>{h.num}</span>
            <span className="stats-hero-label">{h.label}</span>
          </>
        );
        const style = { animationDelay: `${i * 90}ms` };
        return h.to
          ? <Link key={h.label} to={h.to} className="stats-hero-cell is-link" style={style} title={h.title}>{body}</Link>
          : <div key={h.label} className="stats-hero-cell" style={style} title={h.title}>{body}</div>;
      })}
    </div>
  );
}
