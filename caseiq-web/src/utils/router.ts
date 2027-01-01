import { useEffect, useSyncExternalStore } from "react";

/** Every page's address. A guide's own address is `guidePath(slug)`. */
export const PATHS = {
  ask: "/",
  lookup: "/sections",
  browse: "/browse",
  arrest: "/arrest-and-bail",
  rights: "/rights",
  guides: "/guides",
  complaint: "/file-complaint",
  myComplaints: "/my-complaints",
  news: "/news",
  stations: "/stations",
  account: "/account",
  privacy: "/privacy",
  terms: "/terms",
} as const;

export const guidePath = (slug: string) => `${PATHS.guides}/${slug}`;

const withoutEndSlash = (path: string) => path.replace(/\/+$/, "") || "/";

// Each history entry holds how many pages of this site came before it in this
// tab, so a page's own Back button knows whether there is one to return to.
const depthOf = (state: unknown) => (state as { depth?: number } | null)?.depth ?? 0;

let path = withoutEndSlash(window.location.pathname);
let depth = depthOf(window.history.state);
let leaveWarning: string | null = null;
let puttingBack = false;
const listeners = new Set<() => void>();

const mayLeave = () => leaveWarning === null || window.confirm(leaveWarning);

function show(nextPath: string, nextDepth: number) {
  path = nextPath;
  depth = nextDepth;
  for (const listener of listeners) listener();
}

window.addEventListener("popstate", (e) => {
  if (puttingBack) {
    puttingBack = false;
    return;
  }
  const nextDepth = depthOf(e.state);
  // The browser has already moved by now, so staying means moving back again.
  if (nextDepth !== depth && !mayLeave()) {
    puttingBack = true;
    window.history.go(depth - nextDepth);
    return;
  }
  show(withoutEndSlash(window.location.pathname), nextDepth);
});

/** Opens a page of this site as a new history entry. */
export function navigate(to: string): void {
  if (to === path || !mayLeave()) return;
  window.history.pushState({ depth: depth + 1 }, "", to);
  show(to, depth + 1);
  window.scrollTo(0, 0);
}

/** The page before this one, or the Ask page for someone who came straight here. */
export function goBack(): void {
  if (depth > 0) window.history.back();
  else navigate(PATHS.ask);
}

export function usePath(): string {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => path,
  );
}

/** Asks before leaving the page, by link, Back button or closing the tab, while `active`. */
export function useLeaveWarning(active: boolean, message: string): void {
  useEffect(() => {
    if (!active) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    leaveWarning = message;
    return () => {
      window.removeEventListener("beforeunload", warn);
      leaveWarning = null;
    };
  }, [active, message]);
}
