import { API_BASE_URL } from "../api/client";

/** Fetches a complaint's PDF by its signed link and hands it to the browser.
 * A 404 is a link that has expired. Throws if the server can't be reached. */
export async function downloadPdf(id: string, downloadUrl: string): Promise<"saved" | "expired" | "failed"> {
  const res = await fetch(`${API_BASE_URL}${downloadUrl}`);
  if (!res.ok) return res.status === 404 ? "expired" : "failed";
  const file = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = file;
  link.download = `CaseIQ_Complaint_${id}.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(file), 60_000);
  return "saved";
}
