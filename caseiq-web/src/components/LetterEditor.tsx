import { pieces } from "../utils/placeholders";
import styles from "./LetterEditor.module.css";

/**
 * The whole letter in a text area, with each "[fill in: ...]" highlighted.
 * A text area cannot style part of its text, so the same text is laid out
 * underneath it, invisible except for the highlights, with the same font,
 * padding and wrapping. That copy also sets the height, so the text area
 * never scrolls on its own and the highlights stay under their words.
 */
export function LetterEditor({
  value,
  onChange,
  maxLength,
  labelledBy,
  describedBy,
}: {
  value: string;
  onChange: (value: string) => void;
  maxLength: number;
  labelledBy: string;
  describedBy?: string;
}) {
  return (
    <div className={styles.editor}>
      <div className={styles.backdrop} aria-hidden="true" data-testid="letter-highlights">
        {pieces(value).map((p, i) =>
          p.placeholder ? (
            <mark key={i} className={styles.placeholder}>
              {p.text}
            </mark>
          ) : (
            p.text
          ),
        )}
        {/* A final line break needs something after it to take up a line. */}
        {"\u200b"}
      </div>
      <textarea
        className={styles.input}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        maxLength={maxLength}
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        spellCheck
      />
    </div>
  );
}
