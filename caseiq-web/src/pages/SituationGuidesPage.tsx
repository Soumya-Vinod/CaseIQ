import { Link } from "../components/Link";
import { SITUATION_GUIDES } from "../data/situationGuides";
import { guidePath } from "../utils/router";
import styles from "./SituationGuidesPage.module.css";

/** The list of guides. Each guide has its own address, and is reached from
 * here, never from the sidebar directly. */
export function SituationGuidesPage() {
  return (
    <section className={styles.page}>
      <header className={styles.header}>
        <p className={styles.eyebrow}>Situation guides</p>
        <h1 className={styles.title}>What you're entitled to, step by step</h1>
        <p className={styles.subtitle}>
          Not a legal question to type in — a walkthrough for a specific situation. What to do
          right now, what the law says the police must do, and what to say if you're turned away.
        </p>
      </header>
      <div className={styles.rule} aria-hidden="true" />

      <ul className={styles.list}>
        {SITUATION_GUIDES.map((g) => (
          <li key={g.slug}>
            <Link to={guidePath(g.slug)} className={styles.card}>
              <h2 className={styles.cardTitle}>{g.navLabel}</h2>
              <p className={styles.cardSummary}>{g.navSummary}</p>
              <span className={styles.cardLink}>Read the guide →</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
