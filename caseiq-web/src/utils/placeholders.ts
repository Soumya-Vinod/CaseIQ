/**
 * "[fill in: ...]" placeholders in a complaint letter. The same rules as the
 * server's printing (app/services/complaint_letter.py, for_print): a
 * placeholder whose closing "]" was deleted still counts, up to the line's
 * end, and two kinds are optional. Every other one is a detail the letter
 * needs, printed as a blank to fill in by hand.
 */
const PLACEHOLDER = /\[\s*fill in\b[^\]\n]*\]?/gi;
const OPTIONAL = ["any other details", "documents attached"];

export type Piece = { text: string; placeholder: boolean };

/** The letter cut into plain text and placeholders, in order. */
export function pieces(letter: string): Piece[] {
  const out: Piece[] = [];
  let at = 0;
  for (const m of letter.matchAll(PLACEHOLDER)) {
    const start = m.index ?? 0;
    if (start > at) out.push({ text: letter.slice(at, start), placeholder: false });
    out.push({ text: m[0], placeholder: true });
    at = start + m[0].length;
  }
  if (at < letter.length) out.push({ text: letter.slice(at), placeholder: false });
  return out;
}

export function isOptional(placeholder: string): boolean {
  const inner = placeholder.replace(/^\[\s*fill in\b:?\s*/i, "").toLowerCase();
  return OPTIONAL.some((o) => inner.startsWith(o));
}

/** How many placeholders are left, and how many of them the letter needs. */
export function toFillIn(letter: string): { all: number; needed: number } {
  const found = [...letter.matchAll(PLACEHOLDER)].map((m) => m[0]);
  return { all: found.length, needed: found.filter((p) => !isOptional(p)).length };
}
