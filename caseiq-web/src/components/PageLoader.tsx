import { Component, Suspense, type ReactNode } from "react";
import styles from "./PageLoader.module.css";

/**
 * Around every page. A page kept in its own file shows "Loading…" while it
 * arrives. If it never arrives (no connection, or a tab left open since before
 * a new version replaced that file) or a page breaks, the menu and footer stay
 * and this says so, instead of the whole site going blank. Reloading fetches
 * the current version. Give it the page's address as its `key`, so that going
 * to another page clears the message.
 */
export class PageLoader extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <section className={styles.page}>
          <div className={styles.failed} role="alert">
            <p>Couldn't load this page. Check your connection, then reload.</p>
            <button type="button" className={styles.reload} onClick={() => window.location.reload()}>
              Reload
            </button>
          </div>
        </section>
      );
    }
    return (
      <Suspense
        fallback={
          <section className={styles.page}>
            <p role="status">Loading…</p>
          </section>
        }
      >
        {this.props.children}
      </Suspense>
    );
  }
}
