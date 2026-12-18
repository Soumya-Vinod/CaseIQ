import { useState } from "react";
import type { RetrievedSection } from "../api/types";
import type { Citation } from "../utils/citations";
import { ACT_LABELS, actCode, inForceFrom, newCodesFirst } from "../utils/acts";
import { isRedundantTitle } from "../utils/text";
import { JudicialStatusBadge } from "./JudicialStatusBadge";
import { OFFENCE_ATTR_ACTS, OffenceAttributesBlock } from "./OffenceAttributesBlock";
import { ReplacedLawNote } from "./ReplacedLawNote";
import { SectionDetailSheet } from "./SectionDetailSheet";
import styles from "./SourcesPanel.module.css";


const key = (act: string | undefined, section: string | undefined) =>
  `${actCode(act)} ${section?.trim()}`;

/**
 * The sections behind an answer or a complaint draft. The first `inline`
 * sources are shown at once, as compact rows, with "+ N more sources" for the
 * rest. Only sections the answer or draft cites are sources (FE-04); the rest
 * of what search found is under "Also found", collapsed. Current law comes
 * first.
 */
export function SourcesPanel({
  sections,
  citations,
  inline,
  carriedForward = false,
}: {
  sections: RetrievedSection[];
  /** What the answer or draft cites. */
  citations: Citation[];
  /** How many sources show before "+ N more sources": 4 beside the answer,
   * 3 after it (useInlineSources). */
  inline: number;
  /** sections_carried_forward (docs/evaluation.md, follow-up-continuity entry) -- these
   * sections came from the prior turn this session, not a fresh search for this one. The
   * main notice lives in AnswerBriefing (it frames the whole answer); this is the smaller,
   * where-did-THESE-specific-cards-come-from label right where the cards are. */
  carriedForward?: boolean;
}) {
  const [moreOpen, setMoreOpen] = useState(false);
  const [othersOpen, setOthersOpen] = useState(false);
  const [detail, setDetail] = useState<{ act: string; section: string } | null>(null);
  const [triggerEl, setTriggerEl] = useState<HTMLElement | null>(null);

  if (sections.length === 0) {
    return (
      <div className={styles.empty}>
        <p className={styles.emptyTitle}>No cited sections</p>
        <p className={styles.emptyBody}>
          This answer isn't grounded in a specific statutory provision — treat it as general
          context rather than a citation.
        </p>
      </div>
    );
  }

  // One card per section. A response can hold the same section twice: two
  // versions of it, or its Act written two ways ("IPC" and "IPC 1860"). Each
  // copy used to count as its own source, so the same section filled two of
  // the visible places and padded "+ N more sources".
  const seen = new Set<string>();
  const unique = sections.filter((s) => {
    const k = key(s.act, s.section);
    return !seen.has(k) && seen.add(k);
  });
  const ordered = newCodesFirst(unique, (s) => s.act);
  const cited = new Set(citations.map((c) => key(c.act, c.section)));
  const isCited = (s: RetrievedSection) => cited.has(key(s.act, s.section));
  const sources = ordered.filter(isCited);
  const others = ordered.filter((s) => !isCited(s));
  const first = sources.slice(0, inline);
  const rest = sources.slice(inline);

  const rows = (list: RetrievedSection[], lines: 1 | 2) => (
    <ol className={styles.list}>
      {list.map((s, i) => (
        <li key={`${s.act}-${s.section}-${i}`}>
          <SourceRow
            section={s}
            lines={lines}
            onViewDetail={(el) => {
              setTriggerEl(el);
              setDetail({ act: s.act, section: s.section });
            }}
          />
        </li>
      ))}
    </ol>
  );

  return (
    <section className={styles.panel} aria-label="Sources">
      <h2 className={styles.heading}>
        Sources
        {carriedForward && (
          <span className={styles.carriedForwardLabel}>from your previous question</span>
        )}
      </h2>

      {sources.length > 0 ? (
        rows(first, 1)
      ) : (
        <p className={styles.noneCited}>None of the sections search found is cited.</p>
      )}

      {rest.length > 0 && (
        <>
          {moreOpen && rows(rest, 2)}
          <button
            type="button"
            className={styles.moreToggle}
            aria-expanded={moreOpen}
            onClick={() => setMoreOpen((v) => !v)}
          >
            {moreOpen
              ? "Show fewer sources"
              : `+ ${rest.length} more ${rest.length === 1 ? "source" : "sources"}`}
          </button>
        </>
      )}

      {others.length > 0 && (
        <div className={styles.others}>
          <button
            type="button"
            className={styles.othersToggle}
            aria-expanded={othersOpen}
            onClick={() => setOthersOpen((v) => !v)}
          >
            Also found ({others.length}) {othersOpen ? "▾" : "▸"}
          </button>
          {othersOpen && (
            <>
              <p className={styles.othersNote}>
                Search found these too, but they are not cited.
              </p>
              {rows(others, 2)}
            </>
          )}
        </div>
      )}

      {detail && (
        <SectionDetailSheet
          act={detail.act}
          section={detail.section}
          triggerEl={triggerEl}
          onClose={() => setDetail(null)}
        />
      )}
    </section>
  );
}

/**
 * One section as a compact row: act, section number and title on one line,
 * then one or two lines of text. "Show full text" opens the whole text and
 * the section's details.
 */
function SourceRow({
  section,
  lines,
  onViewDetail,
}: {
  section: RetrievedSection;
  lines: 1 | 2;
  onViewDetail: (triggerEl: HTMLElement) => void;
}) {
  const [full, setFull] = useState(false);
  const since = inForceFrom(section.act, section.valid_from);
  const title = section.title && !isRedundantTitle(section.title, section.snippet) ? section.title : null;
  return (
    <article className={styles.row}>
      <header className={styles.rowHeader}>
        <span className={styles.act}>{section.act}</span>
        <span className={styles.sectionNo}>§ {section.section}</span>
        {title && <h3 className={styles.rowTitle}>{title}</h3>}
        {section.recently_amended && <span className={styles.amendedTag}>Recently amended</span>}
      </header>
      <ReplacedLawNote act={section.act} />

      <p className={`${styles.text} ${full ? "" : lines === 1 ? styles.oneLine : styles.twoLines}`}>
        {section.snippet}
      </p>
      <button
        type="button"
        className={styles.showText}
        aria-expanded={full}
        onClick={() => setFull((v) => !v)}
      >
        {full ? "Show less" : "Show full text"}
      </button>

      {full && (
        <div className={styles.details}>
          <p className={styles.actFullName}>{ACT_LABELS[section.act] ?? section.act}</p>
          {section.judicial_status && (
            <div className={styles.statusRow}>
              <JudicialStatusBadge status={section.judicial_status} />
            </div>
          )}
          {OFFENCE_ATTR_ACTS.has(section.act) && (
            <OffenceAttributesBlock
              attrs={section.offence_attributes}
              unavailableReason={section.offence_attributes_unavailable}
            />
          )}
          {/* No relevance figure or version number: relevance is raw search
              similarity that could not be calibrated (the same reason the
              answer hides Match strength), and "Version 1" means nothing to a
              reader on a card. "View full details" still shows the version. */}
          {since && (
            <footer className={styles.meta}>
              <span>In force from {since}</span>
            </footer>
          )}
          <button
            type="button"
            className={styles.viewDetail}
            onClick={(e) => onViewDetail(e.currentTarget)}
          >
            View full details →
          </button>
        </div>
      )}
    </article>
  );
}
