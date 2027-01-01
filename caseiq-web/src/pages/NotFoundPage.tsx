import { Link } from "../components/Link";
import { PATHS } from "../utils/router";
import styles from "./LegalPage.module.css";

export function NotFoundPage() {
  return (
    <section className={styles.page}>
      <h1 className={styles.title}>Page not found</h1>
      <p>
        There is no page at this address. <Link to={PATHS.ask}>Ask a question</Link> or pick a page
        from the menu.
      </p>
    </section>
  );
}
