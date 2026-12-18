/** Shared between SourcesPanel and SectionDetailSheet -- was duplicated in
 * one place, kept in one now that a second consumer needs it. */
export const ACT_LABELS: Record<string, string> = {
  BNS: "Bharatiya Nyaya Sanhita, 2023",
  BNSS: "Bharatiya Nagarik Suraksha Sanhita, 2023",
  BSA: "Bharatiya Sakshya Adhiniyam, 2023",
  IPC: "Indian Penal Code, 1860",
  CrPC: "Code of Criminal Procedure, 1973",
};

const REPLACED_BY: Record<string, string> = { IPC: "BNS", CRPC: "BNSS" };

/** The 2023 code that replaced an Act, for "IPC" as well as "IPC 1860". */
export function replacedBy(act: string | undefined): string | undefined {
  return REPLACED_BY[act?.trim().split(/\s+/)[0].toUpperCase() ?? ""];
}

/** "IPC" for "IPC 1860", "CrPC" for "CRPC". */
export function actCode(act: string | undefined): string {
  const word = act?.trim().split(/\s+/)[0] ?? "";
  return Object.keys(ACT_LABELS).find((code) => code.toUpperCase() === word.toUpperCase()) ?? word;
}

const NEW_CODES = new Set(["BNS", "BNSS", "BSA"]);

export function isNewCode(act: string | undefined): boolean {
  return NEW_CODES.has(actCode(act));
}

/** Current law first, then the old codes, each group in its original order. */
export function newCodesFirst<T>(items: T[], actOf: (item: T) => string | undefined): T[] {
  return [...items.filter((i) => isNewCode(actOf(i))), ...items.filter((i) => !isNewCode(actOf(i)))];
}

/**
 * The stored dates for BNS, BNSS and BSA are document dates, not the day they
 * came into force (CORP-03). All three came into force on 1 July 2024. A
 * display fix until the corpus stores commencement dates.
 */
export function inForceFrom(act: string, validFrom: string | null | undefined): string | null {
  if (isNewCode(act)) return "1 July 2024";
  return validFrom ?? null;
}
