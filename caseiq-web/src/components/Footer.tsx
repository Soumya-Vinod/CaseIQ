import { useAuth } from "../contexts/AuthContext";
import { PATHS } from "../utils/router";
import { Link } from "./Link";
import styles from "./Footer.module.css";

/**
 * Persistent, site-wide disclaimer -- checklist item G5. Renders under every
 * tab's content (mounted once in App.tsx, inside `.content`) rather than as
 * a per-page addition, so "legal information, not legal advice" and the
 * footer links are never one tab away from view. Privacy Policy, Terms of
 * Use, and Account are plain content, not part of the primary eight-tab nav
 * (Sidebar.tsx's NAV_ITEMS) -- reached only from here. See AccountPage's
 * own docstring for why login lives here rather than as a ninth tab.
 */
export function Footer() {
  const { user } = useAuth();
  return (
    <footer className={styles.footer}>
      <p className={styles.disclaimer}>
        CaseIQ provides legal information, not legal advice, and is not a substitute for a
        lawyer or the police. Answers are generated from statutory text and may be incomplete
        or wrong — always verify anything important with a qualified advocate or your nearest
        legal aid clinic.
      </p>
      <div className={styles.links}>
        <Link to={PATHS.account} className={styles.link}>
          {user ? user.full_name : "Log in"}
        </Link>
        <Link to={PATHS.privacy} className={styles.link}>
          Privacy Policy
        </Link>
        <Link to={PATHS.terms} className={styles.link}>
          Terms of Use
        </Link>
      </div>
    </footer>
  );
}
