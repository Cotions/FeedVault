import { createContext, useContext } from "react";

/* App-wide toasts. Lives above the router outlet so a message survives the
   navigation that usually follows it (e.g. deleting the post you are on). */
export const ToastContext = createContext(() => {});
// Closes the toast showing: a page whose toast has gone stale (Review's,
// once the next decision is made).
export const ClearToastContext = createContext(() => {});

// One toast at a time: a new one takes the place of the one showing.
// toast(text, kind = "ok" | "err" | "info", link = { to, label } | { onClick, label } (an action: Undo) | undefined)
// A toast with an action shows longest, and none goes while hovered or
// focused (App.jsx's Toast). An onClick that returns a promise keeps its
// toast, the button busy, until it settles: say the outcome in a toast.
export function useToast() {
  return useContext(ToastContext);
}

export function useClearToast() {
  return useContext(ClearToastContext);
}
