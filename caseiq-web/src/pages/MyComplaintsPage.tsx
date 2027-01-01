import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ComplaintOut } from "../api/types";
import { Link } from "../components/Link";
import { useAuth } from "../contexts/AuthContext";
import { TYPE_LABELS } from "../utils/complaintTypes";
import { downloadPdf } from "../utils/downloadPdf";
import { PATHS } from "../utils/router";
import styles from "./MyComplaintsPage.module.css";

// The most the server returns (GET /complaints/history in app/api/v1/complaints.py).
const HISTORY_LIMIT = 20;

/** The complaints, newest first, or null if they could not be loaded. Anything
 * but a list counts as that: while a new version goes out, the server may be
 * starting, or still be the old one. */
async function loadComplaints(): Promise<ComplaintOut[] | null> {
  try {
    const { data } = await api.GET("/api/v1/complaints/history");
    return Array.isArray(data) ? data : null;
  } catch {
    return null;
  }
}

/** The letter's own subject line, which tells complaints of one type apart. */
const subjectOf = (c: ComplaintOut) => c.generated_draft?.match(/^Subject:[ \t]*(.+)$/m)?.[1];

/** FE-12: a logged-in user's past complaints, each with a working download. */
export function MyComplaintsPage() {
  const { user, loading, loginUnchecked, retryLogin } = useAuth();
  return (
    <section className={styles.page}>
      <header>
        <p className={styles.eyebrow}>Complaints</p>
        <h1 className={styles.title}>Your past complaints</h1>
        <p className={styles.subtitle}>
          Letters you drafted while logged in, newest first. Each one is a draft for reference, not
          legal advice.
        </p>
      </header>
      <div className={styles.rule} aria-hidden="true" />

      {loading ? (
        <p className={styles.note} role="status">
          Checking your session…
        </p>
      ) : loginUnchecked ? (
        <LoadFailed onRetry={retryLogin} />
      ) : user ? (
        <ComplaintList key={user.id} />
      ) : (
        <p className={styles.note}>
          <Link to={PATHS.account}>Log in</Link> to see your past complaints. Complaints drafted
          without logging in are not listed here.
        </p>
      )}
    </section>
  );
}

function LoadFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <div className={styles.failed} role="alert">
      <p>Couldn't load your complaints. Please try again in a few minutes.</p>
      <button type="button" className={styles.button} onClick={onRetry}>
        Try again
      </button>
    </div>
  );
}

function ComplaintList() {
  // undefined while loading, null if it failed.
  const [complaints, setComplaints] = useState<ComplaintOut[] | null>();
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ id: string; text: string } | null>(null);

  useEffect(() => {
    let left = false;
    void loadComplaints().then((list) => {
      if (!left) setComplaints(list);
    });
    return () => {
      left = true;
    };
  }, [attempt]);

  function retry() {
    setComplaints(undefined);
    setAttempt((n) => n + 1);
  }

  async function download(id: string, url: string) {
    setBusy(id);
    setProblem(null);
    try {
      let result = await downloadPdf(id, url);
      if (result === "expired") {
        // The page has been open for over an hour: get new links and use one.
        const fresh = await loadComplaints();
        if (fresh) setComplaints(fresh);
        const newUrl = fresh?.find((c) => c.id === id)?.download_url;
        result = newUrl ? await downloadPdf(id, newUrl) : "failed";
      }
      if (result !== "saved") setProblem({ id, text: "The PDF could not be downloaded. Please try again in a few minutes." });
    } catch {
      setProblem({ id, text: "Could not reach the server. Check your connection and try again." });
    } finally {
      setBusy(null);
    }
  }

  if (complaints === undefined) {
    return (
      <p className={styles.note} role="status">
        Loading your complaints…
      </p>
    );
  }
  if (complaints === null) return <LoadFailed onRetry={retry} />;
  if (complaints.length === 0) {
    return (
      <p className={styles.note}>
        No complaints yet. <Link to={PATHS.complaint}>File a complaint</Link> while logged in and it
        will be listed here.
      </p>
    );
  }
  return (
    <>
      {complaints.some((c) => c.pdf_available && !c.download_url) && (
        <div className={styles.failed} role="alert">
          <p>Couldn't load the download links. Please try again in a few minutes.</p>
          <button type="button" className={styles.button} onClick={retry}>
            Try again
          </button>
        </div>
      )}
      <ul className={styles.list}>
        {complaints.map((c) => (
          <li key={c.id} className={styles.card}>
            <h2 className={styles.cardTitle}>{TYPE_LABELS[c.complaint_type] ?? "Complaint"}</h2>
            {subjectOf(c) && <p className={styles.subject}>{subjectOf(c)}</p>}
            {!c.pdf_available && <p className={styles.subject}>No PDF was made for this complaint.</p>}
            {c.download_url && (
              <button
                type="button"
                className={styles.button}
                disabled={busy !== null}
                aria-label={`Download PDF: ${subjectOf(c) ?? TYPE_LABELS[c.complaint_type] ?? "Complaint"}`}
                onClick={() => void download(c.id, c.download_url!)}
              >
                {busy === c.id ? "Preparing PDF…" : "Download PDF"}
              </button>
            )}
            {problem?.id === c.id && (
              <p className={styles.problem} role="alert">
                {problem.text}
              </p>
            )}
          </li>
        ))}
      </ul>
      {complaints.length >= HISTORY_LIMIT && (
        <p className={styles.note}>Only your {HISTORY_LIMIT} most recent complaints are shown.</p>
      )}
    </>
  );
}
