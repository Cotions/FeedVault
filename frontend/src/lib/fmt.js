export function fmt(n) {
  if (n == null) return "—";
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000)     return (n / 1_000).toFixed(1) + "K";
  return n.toString();
}

export function fmtInt(n) {
  return n == null ? "—" : Number(n).toLocaleString();
}

// The end of ``path`` that tells it from each of ``others``: its last folder
// name, with as many parents before it as it takes ("a/same" and "b/same"
// for two folders named "same"). A path equal to another keeps its name.
export function distinctTail(path, others) {
  const parts = path.split("/").filter(Boolean);
  const rest = others.map(o => o.split("/").filter(Boolean)).filter(o => o.join("/") !== parts.join("/"));
  const tail = k => p => p.slice(-k).join("/");
  let k = 1;
  while (k < parts.length && rest.some(o => tail(k)(o) === tail(k)(parts))) k += 1;
  return tail(k)(parts) || path;
}

// "1 file", "1,204 files"; plural("copy", …, "copies") for an irregular one.
export function plural(n, word, many = `${word}s`) {
  return `${fmtInt(n)} ${n === 1 ? word : many}`;
}

// A video's length: "0:42", "12:05", "1:02:09"; null when not known.
export function fmtDuration(seconds) {
  if (!(seconds > 0)) return null;
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
}

export function fmtBytes(bytes) {
  if (bytes == null) return "—";
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let n = bytes;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${i === 0 ? n : n.toFixed(1)} ${units[i]}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/* Card dates: "now", "12m", "5h", "3d", then "Mar 4", and "Mar 4, 2023" once
   the year differs. Times are Unix seconds. */
export function fmtShortDate(ts, now = Date.now()) {
  if (ts == null) return "—";
  const d = new Date(ts * 1000);
  const diff = (now - d.getTime()) / 1000;
  if (diff >= 0 && diff < 60)     return "now";
  if (diff >= 0 && diff < 3600)   return `${Math.floor(diff / 60)}m`;
  if (diff >= 0 && diff < 86400)  return `${Math.floor(diff / 3600)}h`;
  if (diff >= 0 && diff < 604800) return `${Math.floor(diff / 86400)}d`;
  const label = `${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === new Date(now).getFullYear() ? label : `${label}, ${d.getFullYear()}`;
}

export function fmtFullDate(ts) {
  if (ts == null) return "—";
  return new Date(ts * 1000).toLocaleString(undefined, {
    weekday: "short", year: "numeric", month: "long", day: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

export function fmtIso(ts) {
  if (ts == null) return "";
  return new Date(ts * 1000).toISOString();
}

export function fmtAgo(ts, now = Date.now()) {
  if (ts == null) return "never";
  const s = Math.max(0, Math.round(now / 1000 - ts));
  if (s < 60)    return `${s}s ago`;
  if (s < 3600)  return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  const days = Math.floor(s / 86400);
  if (days < 30) return `${days}d ago`;
  // Past a month, days are hard to read ("1003d"): months, then years.
  const months = Math.max(1, Math.floor(days / 30.44));
  if (days < 365) return months === 1 ? "1 month ago" : `${months} months ago`;
  const years = Math.max(1, Math.floor(days / 365.25));
  return years === 1 ? "1 year ago" : `${years} years ago`;
}

// How long until ``ts`` (Unix seconds): "in 40 s", "in 2 min". Used for a
// job waiting out the pause between downloads, the same on every page (#139).
export function fmtIn(ts, now = Date.now()) {
  const s = Math.max(0, Math.round(ts - now / 1000));
  return s < 60 ? `in ${s} s` : `in ${Math.ceil(s / 60)} min`;
}

/* Post URLs come from downloader metadata, i.e. from the platform. React
   renders a javascript: href as-is, so only web schemes get through. */
export function safeUrl(url, schemes = ["http:", "https:"]) {
  if (!url) return undefined;
  try {
    const u = new URL(String(url));
    return schemes.includes(u.protocol) ? u.href : undefined;
  } catch {
    return undefined;
  }
}

const PLATFORMS = {
  instagram: "Instagram", twitter: "X", x: "X", tiktok: "TikTok", youtube: "YouTube", bluesky: "Bluesky",
  deviantart: "DeviantArt", artstation: "ArtStation", vsco: "VSCO", redgifs: "RedGIFs", douyin: "Douyin",
  bilibili: "Bilibili", telegraph: "Telegraph", vk: "VK", soundcloud: "SoundCloud", niconico: "Niconico",
  smugmug: "SmugMug",
};
export function platformLabel(p) {
  if (!p) return "—";
  return PLATFORMS[p] || p.charAt(0).toUpperCase() + p.slice(1);
}

const SHORT = {
  instagram: "IG", twitter: "X", x: "X", tiktok: "TT", youtube: "YT", deviantart: "DA", artstation: "AS",
  redgifs: "RG", douyin: "DY", dailymotion: "DM", telegraph: "TG", kemono: "KE", coomer: "CO", erome: "ER",
  soundcloud: "SC", mixcloud: "MC", niconico: "NN", newgrounds: "NG", unsplash: "US",
  "500px": "5P", pexels: "PX", smugmug: "SM", facebook: "FB", bandcamp: "BC", odysee: "OD",
};
export function platformShort(p) {
  return SHORT[p] || (p || "").slice(0, 2).toUpperCase();
}

/* What a post's album is: an Instagram highlight title, or a note such as
   "Retweeted by @someone" for posts from gallery-dl. */
export function albumLabel(p) {
  return p === "instagram" ? "Highlight" : "Note";
}

export const KINDS = ["image", "video", "carousel", "story", "text"];

/* First words of a post, for alt text and titles. */
export function excerpt(text, max = 120) {
  const t = (text || "").replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  return t.slice(0, max - 1).replace(/\s+\S*$/, "") + "…";
}

export function postPath(post) {
  return `/p/${encodeURIComponent(post.platform)}/${encodeURIComponent(post.post_id)}`;
}

/* Feed link filtered to one author. Author ids are only unique within a
   platform, so the platform travels with the id. */
export function authorFeedPath(platform, author) {
  const s = new URLSearchParams();
  if (author?.id != null) {
    if (platform) s.set("platform", platform);
    s.set("author", author.id);
  } else if (author?.handle) {
    s.set("q", author.handle);
  }
  return `/?${s}`;
}

/* "2026-09-28 22:17", local time. Table cells where a relative "4m" would read
   as months as easily as minutes. */
export function fmtStamp(ts) {
  if (ts == null) return "—";
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* A list grouped by day (the Trash page's History): "Today", "Yesterday",
   then "Mon Oct 14", with the year once it differs. Local time. */
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
export function fmtDay(ts, now = Date.now()) {
  const d = new Date(ts * 1000);
  const start = t => { const x = new Date(t); x.setHours(0, 0, 0, 0); return x.getTime(); };
  const days = Math.round((start(now) - start(d.getTime())) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  const label = `${WEEKDAYS[d.getDay()]} ${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === new Date(now).getFullYear() ? label : `${label}, ${d.getFullYear()}`;
}

// "09:05", local time: a row under its day's heading.
export function fmtClock(ts) {
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// The feed filtered by one tag.
export function tagFeedPath(name) {
  return `/?${new URLSearchParams({ tag: name })}`;
}
