import type { RetrievedSection } from "../api/types";
import { actCode } from "./acts";

/** A section an answer or draft cites, e.g. act "IPC 1860" and section "445". */
export interface Citation {
  act?: string;
  section?: string;
}

// How each Act can be written in a draft, names split across lines included.
const ACT_NAMES: [string, RegExp][] = [
  ["BNSS", /\bBNSS\b|Bharatiya\s+Nagarik\s+Suraksha\s+Sanhita/gi],
  ["BNS", /\bBNS\b|Bharatiya\s+Nyaya\s+Sanhita/gi],
  ["BSA", /\bBSA\b|Bharatiya\s+Sakshya\s+Adhiniyam/gi],
  ["IPC", /\bIPC\b|Indian\s+Penal\s+Code/gi],
  ["CrPC", /\bCr\.?\s?P\.?\s?C\b|Code\s+of\s+Criminal\s+Procedure/gi],
];
// A section number counts as cited when an Act name is this close to it.
const NEAR = 80;

/**
 * The retrieved sections a free-text draft cites. A section counts when its
 * number appears and the nearest Act name, within a short distance, is its
 * own Act. "Section 85 of the Bharatiya Nyaya Sanhita", "BNS Section 85" and
 * "IPC 498A" all count.
 */
export function citationsInText(text: string, sections: RetrievedSection[]): Citation[] {
  const names = ACT_NAMES.flatMap(([act, re]) =>
    [...text.matchAll(re)].map((m) => ({ act, at: m.index ?? 0, end: (m.index ?? 0) + m[0].length })),
  );
  return sections.filter((s) => {
    const number = s.section.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const mentions = text.matchAll(new RegExp(`(?<![\\dA-Za-z])${number}(?![\\dA-Za-z])`, "gi"));
    return [...mentions].some((m) => {
      const at = m.index ?? 0;
      const distance = (n: { at: number; end: number }) => (n.end <= at ? at - n.end : n.at - at - m[0].length);
      const near = names.filter((n) => Math.abs(distance(n)) <= NEAR);
      if (near.length === 0) return false;
      const nearest = near.reduce((a, b) => (Math.abs(distance(a)) <= Math.abs(distance(b)) ? a : b));
      return nearest.act === actCode(s.act);
    });
  });
}
