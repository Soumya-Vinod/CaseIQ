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
