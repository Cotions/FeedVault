import Icon from "./Icon";

// A page's or card's explanation, behind a "?" next to its title (#258):
// the long text shows on hover and is read out on focus, so the content
// starts right under the title. ``text`` is plain text (it is a title).
export default function HelpTip({ text, label = "About this" }) {
  return (
    <span className="lede-help help-tip" tabIndex={0} role="img" aria-label={`${label}: ${text}`} title={text}>
      <Icon name="info" size={14} />
    </span>
  );
}
