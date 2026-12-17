import { useState } from "react";
import styles from "./IncidentDatePrompt.module.css";

/**
 * An optional follow-up under an answer about something that already
 * happened. The answer above never waits for it: a person in trouble must
 * not be asked for a date before they get help.
 */
export function IncidentDatePrompt({
  onSubmitDate,
  disabled,
}: {
  onSubmitDate: (date: string) => void;
  disabled: boolean;
}) {
  const [date, setDate] = useState("");

  return (
    <section className={styles.card} aria-label="When did this happen?">
      <p className={styles.eyebrow}>Optional</p>
      <p className={styles.body}>
        If you know when this happened, CaseIQ can check which law applied. Criminal law
        changed on 1 July 2024: IPC and CrPC before that date, BNS and BNSS from then on.
      </p>
      <form
        className={styles.row}
        onSubmit={(e) => {
          e.preventDefault();
          if (date) onSubmitDate(date);
        }}
      >
        <label className={styles.dateField}>
          <span className={styles.dateLabel}>Date it happened</span>
          <input
            type="date"
            className={styles.dateInput}
            value={date}
            onChange={(e) => setDate(e.target.value)}
            max={new Date().toISOString().slice(0, 10)}
            disabled={disabled}
          />
        </label>
        <button type="submit" className={styles.continueButton} disabled={disabled || !date}>
          Check with this date
        </button>
      </form>
    </section>
  );
}
