import { useEffect, useRef, useState, type Ref } from "react";
import { api } from "../api/client";
import type { QueryOut } from "../api/types";
import type { StructuredData } from "../api/structuredData";
import { AbstentionCard } from "../components/AbstentionCard";
import { SafetyCard } from "../components/SafetyCard";
import { AnswerBriefing } from "../components/AnswerBriefing";
import { HelplineStrip } from "../components/HelplineStrip";
import { IncidentDatePrompt } from "../components/IncidentDatePrompt";
import { RelatedQuestions } from "../components/RelatedQuestions";
import { SourcesPanel } from "../components/SourcesPanel";
import { useAuth } from "../contexts/AuthContext";
import { CONNECTION_ERROR, describeQueryError, type QueryError } from "../utils/queryError";
import { getSessionId, resetSessionId } from "../utils/session";
import { useInlineSources } from "../utils/useWideLayout";
import { useWaitStage } from "../utils/useWaitStage";
import styles from "./QueryPage.module.css";

// Verified against live retrieval before being put here. The original three
// (2026-08-31) were chosen specifically to EXCLUDE "how do I file an FIR"
// and anything dowry-related -- both were known misses under LocalEmbedder
// at the time (see docs/evaluation.md). The embedding swap to
// LocalOnnxEmbedder (2026-09-06) fixed exactly that gap -- re-verified
// end-to-end against a local backend with the corrected corpus before
// adding them here, not assumed from the retrieval-only numbers alone:
// "file an FIR" now cites CrPC 154/BNSS 173 (the actual FIR sections, old
// and new regime) at confidence 0.49; "dowry harassment" cites IPC 498A at
// rank 1, confidence 0.67. Two of the system's better demonstrations now,
// not queries to avoid.
const EXAMPLE_QUESTIONS = [
  "What is the punishment for theft?",
  "What is the punishment for defamation?",
  "What is the punishment for murder?",
  "How do I file an FIR for a stolen phone?",
  "What is the punishment for dowry harassment?",
];

interface Turn {
  id: string;
  query: string;
  result: QueryOut;
  asLegalQuestion?: boolean;
}

interface QueryOptions {
  incidentDate?: string;
  replaceLastTurn?: boolean;
  // Chosen on the crisis card. Kept with the turn, so that adding a date to the
  // answer does not bring the card back.
  asLegalQuestion?: boolean;
}

const WAIT_MESSAGES = [
  "Searching the corpus…",
  "Still working…",
  "The server is waking up, this can take up to a minute.",
] as const;

// The server sleeps when idle. Asking it for /health as soon as the Ask page
// opens starts it waking while the person types; once per page load is enough.
let wakeSent = false;
function wakeServer() {
  if (wakeSent) return;
  wakeSent = true;
  api.GET("/health").catch(() => {});
}

export function QueryPage() {
  const { user } = useAuth();
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const waitStage = useWaitStage(loading);
  const [error, setError] = useState<QueryError | null>(null);
  const [failedQuery, setFailedQuery] = useState<{ text: string; opts?: QueryOptions } | null>(null);
  // Per-turn thread, not a single replaced `result` (docs/evaluation.md,
  // "Defamation, first turn" entry's own follow-on UI-restructure scoping):
  // the previous single-`result` shape meant every new answer silently
  // erased the one before it, so there was no way to see what you'd already
  // asked in this session -- the exact condition ("stale history from
  // repeated same-session testing, but no visible record of what that
  // history actually was") that made tonight's bug hard to reason about
  // live. Each entry keeps the question that produced it alongside the
  // answer, so the thread itself is the record.
  const [turns, setTurns] = useState<Turn[]>([]);
  const threadEndRef = useRef<HTMLDivElement | null>(null);
  const newestTurnRef = useRef<HTMLElement | null>(null);
  const pageRef = useRef<HTMLElement | null>(null);
  const formRef = useRef<HTMLFormElement | null>(null);
  const newestTurnId = turns.length > 0 ? turns[turns.length - 1].id : null;

  // While a query runs, keep the "Searching…" line in view. When an answer
  // arrives (or replaces the last turn, e.g. once an incident
  // date is added), settle at the TOP of that answer so reading starts at its
  // beginning -- this used to scroll to the end of the thread, which on a
  // phone left a person looking at the last button of the SafetyCard with
  // its message scrolled away. `.turn`'s scroll-margin-top keeps the sticky
  // mobile bar from covering the heading.
  const scrollBehavior = (): ScrollBehavior =>
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  // The pinned question box's height, as --ask-height, so the sticky sources
  // column ends above it however tall the box grows.
  useEffect(() => {
    const form = formRef.current;
    const page = pageRef.current;
    if (!form || !page || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      page.style.setProperty("--ask-height", `${form.offsetHeight}px`);
    });
    observer.observe(form);
    return () => observer.disconnect();
  }, []);
  useEffect(wakeServer, []);
  useEffect(() => {
    if (loading) threadEndRef.current?.scrollIntoView({ behavior: scrollBehavior(), block: "end" });
  }, [loading]);
  useEffect(() => {
    if (newestTurnId) newestTurnRef.current?.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
  }, [newestTurnId]);

  async function runQuery(text: string, opts?: QueryOptions) {
    if (!text.trim() || loading) return;

    setLoading(true);
    setError(null);

    // Never lose what someone typed: a question from an example or suggestion
    // goes into the box too, unless something else has been typed meanwhile.
    function fail(reason: QueryError) {
      setError(reason);
      setFailedQuery({ text, opts });
      if (!opts?.replaceLastTurn) setQuery((box) => (box.trim() ? box : text));
    }

    try {
      const { data, error: apiError, response } = await api.POST(
        "/api/v1/legal/query",
        {
          body: {
            query: text.trim(),
            // FIXED 2026-09-07: hardcoded "en" for every request, guest or
            // logged-in -- fine for a guest (the backend already
            // auto-detects per query whenever the incoming value IS "en",
            // see app.api.v1.legal.process_query), but meant a logged-in
            // user's own `preferred_language` (settable via the profile
            // page's preferences section) could never actually change
            // anything. This is an OVERRIDE of auto-detect, not a
            // replacement for it: a guest, or a logged-in user who's never
            // set a preference, still gets "en" here and full per-query
            // detection exactly as before -- only an explicitly-set
            // preference (anything other than the "en" default) skips
            // detection and forces that language directly.
            language: user?.preferred_language ?? "en",
            // FIXED 2026-09-06: this was hardcoded "" -- and the backend's
            // own follow-up mechanism (app.api.v1.legal._history) returns
            // no history at all for an empty session_id, so no user of the
            // deployed app has ever gotten real multi-turn continuity. One
            // stable id per tab, independent of login. See utils/session.ts.
            session_id: getSessionId(),
            incident_date: opts?.incidentDate ?? null,
            asked_as_legal_question: opts?.asLegalQuestion ?? false,
          },
        },
      );

      if (!data) {
        fail(describeQueryError(response.status, apiError));
        return;
      }

      // Adding the incident date refines the same question, so its answer
      // replaces the earlier one instead of appearing as a second question.
      const turn: Turn = {
        id: crypto.randomUUID(), query: text.trim(), result: data, asLegalQuestion: opts?.asLegalQuestion,
      };
      setTurns((prev) =>
        opts?.replaceLastTurn ? [...prev.slice(0, -1), turn] : [...prev, turn],
      );
      setQuery((box) => (box.trim() === text.trim() ? "" : box));
    } catch {
      fail(CONNECTION_ERROR);
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    void runQuery(query);
  }

  function handleExample(q: string) {
    void runQuery(q);
  }

  function handleFollowUp(q: string) {
    void runQuery(q);
  }

  // Wires the already-existing resetSessionId() (built for logout/account
  // deletion, see utils/session.ts) to a visible control -- the backend
  // half of "new conversation" was already there; this is the button that
  // was missing, and the thing that would have prevented tonight's bug
  // (stale same-session history driving is_new_topic's follow-up
  // misclassification on a question the user considered a fresh start).
  function handleNewConversation() {
    resetSessionId();
    setTurns([]);
    setQuery("");
    setError(null);
  }

  return (
    <section ref={pageRef} className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerRow}>
          <div>
            <p className={styles.eyebrow}>Indian Law, Cited</p>
            <h1 className={styles.title}>Ask a legal question</h1>
          </div>

          {turns.length > 0 && (
            <button
              type="button"
              className={styles.newConversation}
              onClick={handleNewConversation}
            >
              New conversation
            </button>
          )}
        </div>

        <p className={styles.subtitle}>
          Answers are grounded in the actual text of BNS, BNSS, BSA, IPC and
          CrPC — five criminal statutes, every answer cites the section it
          came from.
        </p>
      </header>

      <div className={styles.rule} aria-hidden="true" />

      {turns.length === 0 && !loading && !error && (
        <div className={styles.examples}>
          <p className={styles.examplesLabel}>Try one of these</p>

          <div className={styles.exampleList}>
            {EXAMPLE_QUESTIONS.map((q) => (
              <button
                key={q}
                type="button"
                className={styles.exampleButton}
                onClick={() => handleExample(q)}
              >
                {q}
              </button>
            ))}
          </div>
        </div>
      )}

      {turns.length > 0 && (
        <div className={styles.thread}>
          {turns.map((turn, i) => (
            <TurnBlock
              key={turn.id}
              turn={turn}
              isNewest={i === turns.length - 1}
              articleRef={i === turns.length - 1 ? newestTurnRef : undefined}
              loading={loading}
              onSubmitIncidentDate={(d) =>
                void runQuery(turn.query, {
                  incidentDate: d, replaceLastTurn: true, asLegalQuestion: turn.asLegalQuestion,
                })
              }
              onLegalQuestion={() =>
                void runQuery(turn.query, { replaceLastTurn: true, asLegalQuestion: true })
              }
              onFollowUp={handleFollowUp}
            />
          ))}
        </div>
      )}

      {error && (
        <div className={styles.errorBox} role="alert">
          <p className={styles.errorTitle}>{error.title}</p>
          <p>{error.message}</p>
          {error.canRetry && failedQuery && (
            <button
              type="button"
              className={styles.retry}
              onClick={() => void runQuery(failedQuery.text, failedQuery.opts)}
            >
              Retry
            </button>
          )}
        </div>
      )}
      <p className={styles.loading} role="status">
        {loading ? WAIT_MESSAGES[waitStage] : ""}
      </p>

      <div ref={threadEndRef} className={styles.threadEnd} />

      {/* Pinned to the bottom of the screen, so a new question never needs
          scrolling, however long the answer above it is. */}
      <form ref={formRef} className={styles.form} onSubmit={handleSubmit}>
        {/* A real label, not only aria-label or the placeholder, which goes
            once typing starts (FE-07). Hidden, as the box speaks for itself. */}
        <label htmlFor="question" className={styles.visuallyHidden}>
          Your question
        </label>
        <div className={styles.inputRow}>
          <textarea
            id="question"
            className={styles.textarea}
            placeholder="e.g. What is the punishment for theft?"
            rows={2}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            maxLength={2000}
          />
          <button
            className={styles.submit}
            type="submit"
            disabled={loading || !query.trim()}
          >
            {loading ? "Asking…" : "Ask"}
          </button>
        </div>
      </form>

      <p className={styles.privacyNote}>
          CaseIQ detects and removes common personal details (phone numbers, email
          addresses, Aadhaar/PAN numbers, and similar) before your question reaches our
          AI model. This detection isn't perfect, especially for names and addresses —
          please avoid including a full name or address you don't need to share.
      </p>
    </section>
  );
}

/** The sections an answer cites: what applies, and the punishment cards. */
function citationsOf(result: QueryOut) {
  const sd = (result.structured_data ?? {}) as StructuredData;
  return [...(sd.laws_applicable ?? []), ...(sd.punishments ?? [])];
}

// Only the NEWEST turn always renders its full body; every older turn shows
// just its question by default, with a click to fold it back open for review.
// CHANGED 2026-12-18: the two-column briefing and sources layout became one
// column, with the first sources as compact rows under the answer. With the
// sources collapsed, the right column stood mostly empty beside a long briefing.
function TurnBlock({
  turn,
  isNewest,
  articleRef,
  loading,
  onSubmitIncidentDate,
  onLegalQuestion,
  onFollowUp,
}: {
  turn: Turn;
  isNewest: boolean;
  articleRef?: Ref<HTMLElement>;
  loading: boolean;
  onSubmitIncidentDate: (date: string) => void;
  onLegalQuestion: () => void;
  onFollowUp: (q: string) => void;
}) {
  const { result } = turn;
  // `null` means "no manual override yet" -- deliberately NOT seeded from
  // `isNewest` at mount (that would freeze the value the instant a turn is
  // created, when it's always newest, and never auto-collapse it once a
  // later turn takes over). Recomputing `expanded` from the live `isNewest`
  // prop every render is what makes an older turn collapse automatically
  // the moment it stops being newest, while still letting a user who
  // clicked to review an older turn keep it open across further turns.
  const [expandOverride, setExpandOverride] = useState<boolean | null>(null);
  const inline = useInlineSources();
  const expanded = isNewest || (expandOverride ?? false);

  return (
    <article className={styles.turn} ref={articleRef}>
      {isNewest ? (
        <p className={styles.turnQuery}>{turn.query}</p>
      ) : (
        <button
          type="button"
          className={styles.turnQueryButton}
          onClick={() => setExpandOverride((o) => !(o ?? false))}
          aria-expanded={expanded}
        >
          <span className={styles.turnQueryText}>{turn.query}</span>
          <span className={styles.turnQueryToggleIcon} aria-hidden="true">
            {expanded ? "▾" : "▸"}
          </span>
        </button>
      )}

      {expanded && (
        <>
          {result.safety_response && (
            <section className={styles.sourcesSection}>
              <SafetyCard
                kind={result.safety_response}
                message={result.conversational_summary}
                helplines={result.helplines}
                onLegalQuestion={isNewest && result.can_ask_as_legal_question ? onLegalQuestion : undefined}
                disabled={loading}
              />
            </section>
          )}

          {!result.safety_response && result.abstained && (
            <section className={styles.sourcesSection}>
              <AbstentionCard
                message={result.conversational_summary}
                confidence={result.confidence_score}
                signals={result.abstention_signals}
                helplines={result.helplines}
              />
            </section>
          )}

          {!result.safety_response && !result.abstained && (
            <>
              {/* The answer first, in reading order at every width. From
                  1024 px the sources sit beside it in a sticky column;
                  below that they follow the whole answer. */}
              <div className={styles.turnGrid}>
                <div className={styles.answerColumn}>
                  <section className={styles.answer}>
                    <AnswerBriefing result={result} />
                  </section>

                  {isNewest && result.offer_incident_date && (
                    <section className={styles.relatedSection}>
                      <IncidentDatePrompt
                        disabled={loading}
                        onSubmitDate={onSubmitIncidentDate}
                      />
                    </section>
                  )}

                  {result.related_questions.length > 0 && (
                    <section className={styles.relatedSection}>
                      <RelatedQuestions
                        questions={result.related_questions}
                        onSelect={onFollowUp}
                        disabled={loading}
                      />
                    </section>
                  )}

                  <div className={styles.helplineRow}>
                    <HelplineStrip helplines={result.helplines} />
                  </div>
                </div>

                <aside className={styles.sourcesColumn}>
                  <SourcesPanel
                    sections={result.legal_sections}
                    citations={citationsOf(result)}
                    inline={inline}
                    carriedForward={result.sections_carried_forward}
                  />
                </aside>
              </div>
            </>
          )}

          {result.corpus_version_id && (
            <p className={styles.turnMeta}>
              Corpus version {result.corpus_version_id.slice(0, 8)}
            </p>
          )}
        </>
      )}
    </article>
  );
}
