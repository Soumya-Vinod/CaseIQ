import { useEffect, useState } from "react";

/** When the wait messages change, in milliseconds after a request starts. */
export const STILL_WORKING_AFTER = 5_000;
export const WAKING_UP_AFTER = 20_000;

/**
 * How long a request has been running: 0 at first, 1 after 5 s, 2 after 20 s.
 * The free server sleeps when idle, and its first answer can take most of a
 * minute (38.5 s measured), so a single "Searching…" line looks frozen.
 */
export function useWaitStage(waiting: boolean): 0 | 1 | 2 {
  const [stage, setStage] = useState<0 | 1 | 2>(0);
  useEffect(() => {
    if (!waiting) return;
    const timers = [
      setTimeout(() => setStage(1), STILL_WORKING_AFTER),
      setTimeout(() => setStage(2), WAKING_UP_AFTER),
    ];
    return () => {
      timers.forEach(clearTimeout);
      setStage(0); // the next request starts from the first message
    };
  }, [waiting]);
  return waiting ? stage : 0;
}
