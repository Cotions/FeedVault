import { Link } from "react-router-dom";
import { ProfileEffectMenu as VltProfileEffectMenu } from "vlt-ui";

export default function ProfileEffectMenu(props) {
  return (
    <VltProfileEffectMenu
      entityLabel="creator"
      renderStudioAction={({ close, Icon }) => (
        <Link to="/settings#appearance" className="pfx-option pfx-option-studio" onClick={close}>
          <span className="pfx-option-check"><Icon name="code" size={12} /></span>
          <span className="pfx-option-text">
            <span className="pfx-option-label">Open Effects Studio…</span>
            <span className="pfx-option-hint">Create or tweak custom designs</span>
          </span>
        </Link>
      )}
      {...props}
    />
  );
}
