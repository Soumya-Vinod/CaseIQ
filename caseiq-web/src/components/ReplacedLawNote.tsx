import { replacedBy } from "../utils/acts";
import styles from "./ReplacedLawNote.module.css";

/** Shown next to every IPC or CrPC citation, which are listed after the
 * current law. It speaks about the Act, not the section: some old sections
 * have no current equivalent. */
export function ReplacedLawNote({ act, section }: { act?: string; section?: string }) {
  const newAct = replacedBy(act);
  if (!newAct) return null;
  return (
    <p className={styles.labels}>
      <span className={`${styles.label} ${styles.oldLaw}`}>Old law equivalent</span>{" "}
      <span className={styles.label}>
        {section && `${act} § ${section}: `}Replaced by {newAct} from 1 July 2024
      </span>
    </p>
  );
}
