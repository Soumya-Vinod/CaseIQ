import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { ComplaintIn, ComplaintOut, ComplaintType } from "../api/types";
import { LetterEditor } from "../components/LetterEditor";
import { SafetyCard } from "../components/SafetyCard";
import { SourcesPanel } from "../components/SourcesPanel";
import { citationsInText } from "../utils/citations";
import { toFillIn } from "../utils/placeholders";
import { useInlineSources } from "../utils/useWideLayout";
import styles from "./ComplaintPage.module.css";

// "fir" stays readable so stored complaints still load, but it is not offered:
// a citizen gives information or makes a complaint, and the police register
// the FIR.
const TYPE_LABELS: Record<ComplaintType, string> = {
  fir: "First Information Report (FIR)",
  written_complaint: "Written Complaint",
  magistrate_complaint: "Magistrate Complaint",
  consumer_complaint: "Consumer Complaint",
  cyber_complaint: "Cyber Complaint",
};

const OFFERED_TYPES = (Object.keys(TYPE_LABELS) as ComplaintType[]).filter((t) => t !== "fir");

/** Today in the browser's own time zone, as YYYY-MM-DD. */
function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

type FormState = Omit<ComplaintIn, "complaint_type" | "language"> & {
  complaint_type: ComplaintType | "";
  language: "en" | "hi" | "mr" | "ta";
};

const EMPTY: FormState = {
  complaint_type: "",
  complainant_name: "",
  complainant_address: "",
  complainant_phone: "",
  police_station_name: "",
  police_station_address: "",
  incident_date: "",
  incident_location: "",
  incident_description: "",
  accused_details: "",
  witnesses: "",
  evidence_description: "",
  relief_sought: "",
  language: "en",
};

// Each step's own required fields -- gates the "Next" button, not just final
// submit, so a guided step can't be skipped past silently empty.
const STEPS = [
  { key: "incident", label: "Incident", required: ["complaint_type", "incident_date", "incident_location"] as const },
  { key: "parties", label: "Parties", required: ["complainant_name", "complainant_address"] as const },
  { key: "narrative", label: "What happened", required: ["incident_description"] as const },
  { key: "relief", label: "Relief sought", required: [] as const },
] satisfies { key: string; label: string; required: readonly (keyof FormState)[] }[];

export function ComplaintPage() {
  const [step, setStep] = useState(0);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ComplaintOut | null>(null);

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  const missing = STEPS[step].required.filter((k) => !String(form[k] ?? "").trim());
  // Dates compare correctly as YYYY-MM-DD text.
  const futureDate = step === 0 && form.incident_date > today();
  const canAdvance = missing.length === 0 && !futureDate;

  async function submit() {
    setLoading(true);
    setError(null);
    try {
      const { data, error: apiError } = await api.POST("/api/v1/complaints", {
        body: { ...form, complaint_type: form.complaint_type as ComplaintType },
      });
      if (apiError) {
        const { code, message } = (apiError as { error?: { code?: string; message?: string } }).error ?? {};
        setError(
          code === "crisis_support" && message
            ? message
            : "Something went wrong drafting the complaint. Please try again.",
        );
        return;
      }
      setResult(data);
    } catch {
      setError("Could not reach the server. Check your connection and try again.");
    } finally {
      setLoading(false);
    }
  }

  function startOver() {
    setResult(null);
    setForm(EMPTY);
    setStep(0);
    setError(null);
  }

  if (result) {
    return <ComplaintResult result={result} onStartOver={startOver} />;
  }

  return (
    <section className={styles.page}>
      <header className={styles.header}>
        <p className={styles.eyebrow}>Draft a Complaint</p>
        <h1 className={styles.title}>File a complaint</h1>
        <p className={styles.subtitle}>
          A guided draft, grounded in the same statutory corpus as every CaseIQ answer — the
          sections it cites are the sections it actually found, never invented. Review with a
          qualified advocate before filing.
        </p>
      </header>
      <div className={styles.rule} aria-hidden="true" />

      <ol className={styles.stepper} aria-label="Form progress">
        {STEPS.map((s, i) => (
          <li
            key={s.key}
            className={`${styles.step} ${i === step ? styles.stepActive : ""} ${i < step ? styles.stepDone : ""}`}
          >
            <span className={styles.stepNum}>{i < step ? "✓" : i + 1}</span>
            <span className={styles.stepLabel}>{s.label}</span>
          </li>
        ))}
      </ol>

      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          if (step < STEPS.length - 1) setStep(step + 1);
          else void submit();
        }}
      >
        {step === 0 && (
          <fieldset className={styles.fieldset}>
            <label className={styles.field}>
              <span className={styles.label}>Type of complaint</span>
              <select
                className={styles.select}
                value={form.complaint_type}
                onChange={(e) => set("complaint_type", e.target.value as ComplaintType)}
              >
                <option value="" disabled>
                  Select a type…
                </option>
                {OFFERED_TYPES.map((v) => (
                  <option key={v} value={v}>
                    {TYPE_LABELS[v]}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Date of incident</span>
              <input
                className={styles.input}
                type="date"
                max={today()}
                value={form.incident_date}
                onChange={(e) => set("incident_date", e.target.value)}
                aria-invalid={futureDate}
                aria-describedby={futureDate ? "incident-date-error" : undefined}
              />
              {futureDate && (
                <span id="incident-date-error" className={styles.fieldError} role="alert">
                  The date can't be in the future
                </span>
              )}
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Location of incident</span>
              <input
                className={styles.input}
                placeholder="e.g. Residence in Shivajinagar, Pune"
                value={form.incident_location}
                onChange={(e) => set("incident_location", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Police station (if known)</span>
              <input
                className={styles.input}
                placeholder="e.g. Shivajinagar Police Station"
                value={form.police_station_name}
                onChange={(e) => set("police_station_name", e.target.value)}
              />
            </label>
          </fieldset>
        )}

        {step === 1 && (
          <fieldset className={styles.fieldset}>
            <p className={styles.privacyNote}>
              Your own name, address and phone number above are removed before this draft
              is sent to our AI model, and restored only in the letter shown to you. Detection
              is less reliable for names and addresses written into the free-text fields below
              (e.g. the accused's details) — please avoid including more than you need to.
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Your full name</span>
              <input
                className={styles.input}
                value={form.complainant_name}
                onChange={(e) => set("complainant_name", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Your address</span>
              <textarea
                className={styles.textarea}
                value={form.complainant_address}
                onChange={(e) => set("complainant_address", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Your phone (optional)</span>
              <input
                className={styles.input}
                type="tel"
                value={form.complainant_phone}
                onChange={(e) => set("complainant_phone", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Accused / other party details</span>
              <textarea
                className={styles.textarea}
                placeholder="Name, relationship to you, address if known"
                value={form.accused_details}
                onChange={(e) => set("accused_details", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Witnesses (optional)</span>
              <textarea
                className={styles.textarea}
                value={form.witnesses}
                onChange={(e) => set("witnesses", e.target.value)}
              />
            </label>
          </fieldset>
        )}

        {step === 2 && (
          <fieldset className={styles.fieldset}>
            <label className={styles.field}>
              <span className={styles.label}>What happened</span>
              <textarea
                className={styles.textareaLarge}
                placeholder="Describe the incident in your own words, as fully as you can."
                value={form.incident_description}
                onChange={(e) => set("incident_description", e.target.value)}
                maxLength={4000}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Evidence available (optional)</span>
              <textarea
                className={styles.textarea}
                placeholder="e.g. medical report, photographs, messages"
                value={form.evidence_description}
                onChange={(e) => set("evidence_description", e.target.value)}
              />
            </label>
          </fieldset>
        )}

        {step === 3 && (
          <fieldset className={styles.fieldset}>
            <label className={styles.field}>
              <span className={styles.label}>What relief are you seeking?</span>
              <textarea
                className={styles.textareaLarge}
                placeholder="e.g. Registration of an FIR, a protection order, return of property"
                value={form.relief_sought}
                onChange={(e) => set("relief_sought", e.target.value)}
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Draft language</span>
              <select
                className={styles.select}
                value={form.language}
                onChange={(e) => set("language", e.target.value as FormState["language"])}
              >
                <option value="en">English</option>
                <option value="hi">Hindi</option>
                <option value="mr">Marathi</option>
                <option value="ta">Tamil</option>
              </select>
            </label>
          </fieldset>
        )}

        {error && <div className={styles.errorBox} role="alert">{error}</div>}

        <div className={styles.navRow}>
          {step > 0 && (
            <button type="button" className={styles.backButton} onClick={() => setStep(step - 1)}>
              Back
            </button>
          )}
          <button
            type="submit"
            className={styles.nextButton}
            disabled={!canAdvance || loading}
          >
            {loading
              ? "Drafting…"
              : step < STEPS.length - 1
                ? "Next"
                : "Generate draft"}
          </button>
        </div>
        {missing.length > 0 && (
          <p className={styles.hint}>Fill in the required fields above to continue.</p>
        )}
      </form>
    </section>
  );
}

// The server's limit on a saved letter (DRAFT_MAX_CHARS in app/schemas/complaint.py).
const LETTER_MAX_CHARS = 10_000;

/** The signed link's token, which lets this page save without a login. */
function linkToken(downloadUrl: string | null | undefined): string {
  if (!downloadUrl) return "";
  return new URL(downloadUrl, "http://link").searchParams.get("token") ?? "";
}

function ComplaintResult({
  result,
  onStartOver,
}: {
  result: ComplaintOut;
  onStartOver: () => void;
}) {
  const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";
  const inline = useInlineSources();
  const [complaint, setComplaint] = useState(result);
  const [letter, setLetter] = useState(result.generated_draft ?? "");
  const [saved, setSaved] = useState(result.generated_draft ?? "");
  const [busy, setBusy] = useState<"saving" | "downloading" | null>(null);
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null);
  // The sources are those of the letter as drafted, and stay as they are
  // while the user edits it.
  const citations = useMemo(
    () => citationsInText(result.generated_draft ?? "", result.legal_sections),
    [result],
  );
  const left = toFillIn(letter);
  const unsaved = letter !== saved;

  // Leaving the page would lose edits that are not saved.
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  /** Saves the letter as it stands; the PDF is rebuilt from it. */
  async function save(): Promise<ComplaintOut | null> {
    const text = letter;
    const { data, response } = await api.PUT("/api/v1/complaints/{complaint_id}/draft", {
      params: { path: { complaint_id: complaint.id } },
      body: { text, token: linkToken(complaint.download_url) },
    });
    if (!data) {
      setMessage({
        error: true,
        text:
          response.status === 404
            ? "Your changes could not be saved: the link to this draft lasts one hour. Copy your letter before leaving the page."
            : response.status === 422
              ? "Your changes could not be saved: the letter is empty, too long, or holds characters that cannot be printed."
              : "Your changes could not be saved. Please try again.",
      });
      return null;
    }
    setComplaint(data);
    setSaved(text);
    return data;
  }

  async function saveOnly() {
    setBusy("saving");
    setMessage(null);
    try {
      if (await save()) setMessage({ error: false, text: "Changes saved." });
    } catch {
      setMessage({ error: true, text: "Could not reach the server. Check your connection and try again." });
    } finally {
      setBusy(null);
    }
  }

  // The PDF is always built from the letter on screen: unsaved edits are
  // saved first, then the PDF is fetched and handed to the browser.
  async function download() {
    setBusy("downloading");
    setMessage(null);
    try {
      const current = unsaved ? await save() : complaint;
      if (!current?.download_url) return;
      const res = await fetch(`${baseUrl}${current.download_url}`);
      if (!res.ok) {
        setMessage({
          error: true,
          text: "The PDF could not be downloaded: the link lasts one hour. Copy your letter instead.",
        });
        return;
      }
      const file = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = file;
      link.download = `CaseIQ_Complaint_${current.id}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(file), 60_000);
    } catch {
      setMessage({ error: true, text: "Could not reach the server. Check your connection and try again." });
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className={styles.page}>
      {result.safety_response && (
        <SafetyCard kind={result.safety_response} helplines={result.helplines ?? []} />
      )}
      <header className={styles.header}>
        <p className={styles.eyebrow}>Draft Ready</p>
        <h1 className={styles.title}>Your complaint draft</h1>
        <p className={styles.subtitle}>
          Read and edit the letter before downloading. This is a template for reference, not legal
          advice — have it reviewed by a qualified advocate before you file it.
        </p>
      </header>
      <div className={styles.rule} aria-hidden="true" />

      {/* The letter first, in reading order at every width. From 1024 px the
          sources sit beside it in a sticky column; below that they follow it. */}
      <div className={styles.resultGrid}>
        <div className={styles.letterColumn}>
          <div className={styles.disclaimer}>{result.disclaimer}</div>

          <section className={styles.draftSection}>
            <h2 className={styles.sectionHeading} id="letter-heading">
              Your letter
            </h2>
            {result.generated_draft ? (
              <>
                <p className={styles.editHint} id="letter-hint">
                  You can change any part of it. Replace each highlighted [fill in: …] with your own
                  details, or delete it.
                </p>
                <p className={styles.fillInCount} id="letter-count" aria-live="polite">
                  {left.all > 0
                    ? `${left.all} detail${left.all === 1 ? "" : "s"} still to fill in`
                    : ""}
                </p>
                <LetterEditor
                  value={letter}
                  onChange={(v) => {
                    setLetter(v);
                    setMessage(null);
                  }}
                  maxLength={LETTER_MAX_CHARS}
                  labelledBy="letter-heading"
                  describedBy="letter-hint letter-count"
                />
              </>
            ) : (
              <div className={styles.draftEmpty}>
                The draft could not be generated. Nothing was downloaded or saved — try again, or
                file directly with your local police station.
              </div>
            )}
          </section>

          <div className={styles.actions}>
            {result.generated_draft && (
              <button
                type="button"
                className={styles.saveButton}
                onClick={saveOnly}
                disabled={!unsaved || busy !== null || !letter.trim()}
              >
                {busy === "saving" ? "Saving…" : unsaved ? "Save changes" : "Saved"}
              </button>
            )}
            {complaint.pdf_available && complaint.download_url ? (
              <>
                {left.needed > 0 && (
                  <p className={styles.blankNote}>
                    Some details are blank in the PDF, fill them in by hand before submitting.
                  </p>
                )}
                <button
                  type="button"
                  className={styles.downloadButton}
                  onClick={download}
                  disabled={busy !== null || !letter.trim()}
                >
                  {busy === "downloading" ? "Preparing PDF…" : "Download PDF"}
                </button>
                <p className={styles.downloadNote}>
                  This download link works for 1 hour. Save the PDF now.
                </p>
              </>
            ) : (
              <p className={styles.pdfUnavailable}>
                PDF generation failed for this draft — the text above is still yours to copy.
              </p>
            )}
            <p
              className={message?.error ? styles.saveError : styles.saveStatus}
              role={message?.error ? "alert" : "status"}
            >
              {message?.text ?? ""}
            </p>
            <button type="button" className={styles.startOverButton} onClick={onStartOver}>
              Start a new complaint
            </button>
          </div>
        </div>

        <aside className={styles.sourcesColumn}>
          {/* Sources are the sections the draft cites; the rest are under "Also found". */}
          <SourcesPanel sections={result.legal_sections} citations={citations} inline={inline} />
        </aside>
      </div>
    </section>
  );
}
