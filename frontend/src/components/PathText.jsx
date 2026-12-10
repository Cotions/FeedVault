import { useToast } from "../lib/toast";
import Icon from "./Icon";

/* A folder path on one line (#268): too long, it loses its start, not its
   end (the folder's own name), behind an ellipsis on the left (direction
   trick: rtl on the box, the path itself kept ltr in a <bdi>). The full
   path is in the title (``what``: "Media root: /…"), and a button copies it. */
export default function PathText({ path, what, className = "" }) {
  const toast = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(path);
      toast("Path copied.");
    } catch {
      toast("Could not copy; select the path instead.", "err");
    }
  }
  return (
    <span className={`path-line ${className}`}>
      <code className="path-text" title={what ? `${what}: ${path}` : path}><bdi dir="ltr">{path}</bdi></code>
      <button type="button" className="del-btn path-copy" onClick={copy} aria-label={`Copy ${path}`} title="Copy the path">
        <Icon name="copy" size={13} />
      </button>
    </span>
  );
}
