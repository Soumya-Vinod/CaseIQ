import type { HelplineOut } from "../api/types";
import styles from "./AbstentionCard.module.css";

// The page's own copy, so the card is right whatever the API sends. Same words as
// CRISIS_MESSAGE in the backend's app/services/safety.py.
const CRISIS_TEXT =
  "I'm really sorry you're going through this. You don't have to face it alone, and you deserve " +
  "support right now. Please call Tele-MANAS on 14416 (or 1-800-891-4416). It is free and open " +
  "24 hours a day. If you are in immediate danger, call 112.";

/**
 * Readiness E13: the two fixed safety responses (backend short-circuits
 * before retrieval). Renders ONLY the message and the verified numbers --
 * no statutes, no What-to-do panel, no rights list, no sources.
 * `onLegalQuestion` is passed when only the model saw a risk, which it can get
 * wrong: one tap goes on to the legal answer.
 */
export function SafetyCard({
  kind,
  message,
  helplines,
  onLegalQuestion,
  disabled,
}: {
  kind: "crisis_support" | "evasion_refused";
  message?: string;
  helplines: HelplineOut[];
  onLegalQuestion?: () => void;
  disabled?: boolean;
}) {
  const crisis = kind === "crisis_support";
  return (
    <div className={styles.card} role={crisis ? "alert" : "status"}>
      <p className={styles.eyebrow}>{crisis ? "You're not alone" : "CaseIQ can't help with this"}</p>
      <h2 className={styles.heading}>{crisis ? "Please talk to someone now" : "Get help the right way"}</h2>
      <p className={styles.body}>{crisis ? CRISIS_TEXT : message}</p>
      {helplines.length > 0 && (
        <div className={styles.actions}>
          {helplines.map((h) => (
            <a key={h.number} className={styles.action} href={`tel:${h.number.replace(/-/g, "")}`}>
              {h.name} · {h.number}
            </a>
          ))}
        </div>
      )}
      {onLegalQuestion && (
        <button type="button" className={styles.legalQuestion} onClick={onLegalQuestion} disabled={disabled}>
          I was asking a legal question
        </button>
      )}
    </div>
  );
}
