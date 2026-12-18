import { useState } from "react";
import type { RetrievedSection } from "../api/types";
import { ACT_LABELS, actCode, inForceFrom, newCodesFirst } from "../utils/acts";
import { isRedundantTitle } from "../utils/text";
import { JudicialStatusBadge } from "./JudicialStatusBadge";
import { OFFENCE_ATTR_ACTS, OffenceAttributesBlock } from "./OffenceAttributesBlock";
import { ReplacedLawNote } from "./ReplacedLawNote";
import { SectionDetailSheet } from "./SectionDetailSheet";
import styles from "./SourcesPanel.module.css";

/** A section the answer cites, as "act section", e.g. "IPC 1860" + "445". */
export interface Citation {
  act?: string;
  section?: string;
}

const key = (act: string | undefined, section: string | undefined) =>
  `${actCode(act)} ${section?.trim()}`;

/**
 * The sections behind an answer. Collapsed to "N sources" by default, so the
 * answer and the question box stay close together. Only sections the answer
 * cites are listed as sources (FE-04); the rest of what search found is under
 * "Also found", collapsed. Current law comes first. Without `citations` (the
 * complaint page, where every section is one the draft may cite), all are
 * sources and the list starts open.
 */
export function SourcesPanel({
  sections,
  citations,
  carriedForward = false,
}: {
  sections: RetrievedSection[];
  /** laws_applicable and punishments from the answer. */
  citations?: Citation[];
  /** sections_carried_forward (docs/evaluation.md, follow-up-continuity entry) -- these
   * sections came from the prior turn this session, not a fresh search for this one. The
   * main notice lives in AnswerBriefing (it frames the whole answer); this is the smaller,
   * where-did-THESE-specific-cards-come-from label right where the cards are. */
  carriedForward?: boolean;
}) {
  const [open, setOpen] = useState(citations === undefined);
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

  const ordered = newCodesFirst(sections, (s) => s.act);
  const cited = citations && new Set(citations.map((c) => key(c.act, c.section)));
  const isCited = (s: RetrievedSection) => !cited || cited.has(key(s.act, s.section));
  const sources = ordered.filter(isCited);
  const others = ordered.filter((s) => !isCited(s));

  const cards = (list: RetrievedSection[]) => (
    <ol className={styles.list}>
      {list.map((s, i) => (
        <li key={`${s.act}-${s.section}-${i}`}>
          <SourceCard
            section={s}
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
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <span>
            {sources.length} {sources.length === 1 ? "source" : "sources"}
          </span>
          <span className={styles.toggleIcon} aria-hidden="true">{open ? "▾" : "▸"}</span>
        </button>
        {carriedForward && (
          <span className={styles.carriedForwardLabel}>from your previous question</span>
        )}
      </h2>

      {open && (
        <>
          {sources.length > 0 ? (
            cards(sources)
          ) : (
            <p className={styles.noneCited}>The answer cites none of the sections search found.</p>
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
                    Search found these too, but the answer does not rely on them.
                  </p>
                  {cards(others)}
                </>
              )}
            </div>
          )}
        </>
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

const PREVIEW_CHARS = 220;

/** The start of the text, cut at a word, or null when it is short already. */
function preview(text: string): string | null {
  if (text.length <= PREVIEW_CHARS + 40) return null;
  const cut = text.slice(0, PREVIEW_CHARS);
  return cut.slice(0, cut.lastIndexOf(" ") > 0 ? cut.lastIndexOf(" ") : PREVIEW_CHARS);
}

function SourceCard({
  section,
  onViewDetail,
}: {
  section: RetrievedSection;
  onViewDetail: (triggerEl: HTMLElement) => void;
}) {
  const [full, setFull] = useState(false);
  const short = preview(section.snippet);
  const since = inForceFrom(section.act, section.valid_from);
  return (
    <article className={styles.card}>
      <header className={styles.cardHeader}>
        <div className={styles.locus}>
          <span className={styles.act}>{section.act}</span>
          <span className={styles.sectionNo}>§ {section.section}</span>
        </div>
        {section.recently_amended && <span className={styles.amendedTag}>Recently amended</span>}
      </header>

      <p className={styles.actFullName}>{ACT_LABELS[section.act] ?? section.act}</p>
      <ReplacedLawNote act={section.act} />

      {section.title && !isRedundantTitle(section.title, section.snippet) && (
        <h3 className={styles.title}>{section.title}</h3>
      )}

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

      <p className={styles.text}>
        {short && !full ? short : section.snippet}
        {((short && !full) || !/[.;”"]\s*$/.test(section.snippet)) && (
          <span className={styles.ellipsis}> …</span>
        )}
      </p>
      {short && (
        <button
          type="button"
          className={styles.showText}
          aria-expanded={full}
          onClick={() => setFull((v) => !v)}
        >
          {full ? "Show less" : "Show full text"}
        </button>
      )}

      <footer className={styles.meta}>
        {since && <span>In force from {since}</span>}
        {section.version_no != null && <span>Version {section.version_no}</span>}
        {section.similarity != null && (
          <span>Relevance {(section.similarity * 100).toFixed(0)}%</span>
        )}
      </footer>

      <button
        type="button"
        className={styles.viewDetail}
        onClick={(e) => onViewDetail(e.currentTarget)}
      >
        View full details →
      </button>
    </article>
  );
}
