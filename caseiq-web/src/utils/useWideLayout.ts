import { useSyncExternalStore } from "react";

/** Two columns, answer and sources, from this width. Kept in sync by value
 * with the `@media (min-width: 1024px)` rules in QueryPage.module.css and
 * ComplaintPage.module.css. */
export const WIDE_LAYOUT = "(min-width: 1024px)";

function subscribe(onChange: () => void) {
  const query = window.matchMedia?.(WIDE_LAYOUT);
  query?.addEventListener("change", onChange);
  return () => query?.removeEventListener("change", onChange);
}

/** True while the screen is wide enough for sources beside the answer. */
export function useWideLayout(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia?.(WIDE_LAYOUT).matches ?? false,
    () => false,
  );
}

/** Sources shown before "+ N more sources": 4 beside the answer, 3 after it. */
export function useInlineSources(): number {
  return useWideLayout() ? 4 : 3;
}
