import type { ComplaintType } from "../api/types";

// "fir" stays readable so stored complaints still load, but it is not offered:
// a citizen gives information or makes a complaint, and the police register
// the FIR.
export const TYPE_LABELS: Record<ComplaintType, string> = {
  fir: "First Information Report (FIR)",
  written_complaint: "Written Complaint",
  magistrate_complaint: "Magistrate Complaint",
  consumer_complaint: "Consumer Complaint",
  cyber_complaint: "Cyber Complaint",
};
