import type { HelplineOut } from "../api/types";
import styles from "./HelplineStrip.module.css";

const TELE_MANAS = "14416";

/**
 * Compact version of the same verified table AbstentionCard shows in full —
 * "alongside answers", per C4, not just on the refusal path. A resolved
 * answer isn't necessarily the end of what someone needs; this stays
 * low-key (a single wrapped line) rather than competing with the answer
 * itself for attention. Tele-MANAS comes only with a legal question about
 * suicide, as one quiet line of its own rather than an urgent number.
 */
export function HelplineStrip({ helplines }: { helplines: HelplineOut[] }) {
  if (helplines.length === 0) return null;
  const urgent = helplines.filter((h) => h.number !== TELE_MANAS);
  return (
    <>
      {urgent.length > 0 && <Urgent helplines={urgent} />}
      {urgent.length < helplines.length && (
        <p className={styles.support}>
          If this is affecting you or someone close to you, Tele-MANAS is free and open 24x7:{" "}
          <a className={styles.link} href={`tel:${TELE_MANAS}`}>
            {TELE_MANAS}
          </a>
          .
        </p>
      )}
    </>
  );
}

function Urgent({ helplines }: { helplines: HelplineOut[] }) {
  return (
    <div className={styles.strip}>
      <span className={styles.label}>Need help now?</span>
      {helplines.map((h, i) => (
        <span key={h.number}>
          <a className={styles.link} href={`tel:${h.number}`}>
            {h.name} {h.number}
          </a>
          {i < helplines.length - 1 && <span className={styles.sep}>·</span>}
        </span>
      ))}
    </div>
  );
}
