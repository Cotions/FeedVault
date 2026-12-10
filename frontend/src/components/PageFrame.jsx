// The one panel every page sits in: its PageHeader in the top row, then
// the page's content, on the same surface on every page (Feed, Creators,
// Settings alike). A page's own cards directly inside it lose their box and
// read as sections of the panel (index.css, .page-frame). Any other prop
// (a ref, a focus handler, a role) goes to the panel's element.
import { forwardRef } from "react";

const PageFrame = forwardRef(function PageFrame({ className, children, ...rest }, ref) {
  return (
    <div ref={ref} className={className ? `page-frame ${className}` : "page-frame"} {...rest}>
      {children}
    </div>
  );
});

export default PageFrame;
