export interface QueryError {
  title: string;
  message: string;
  /** False when asking the same question again cannot help. */
  canRetry: boolean;
}

/** `body` is the API's error envelope, or anything at all if a proxy answered. */
export function describeQueryError(status: number, body: unknown): QueryError {
  const error = (body as { error?: { code?: string; message?: string } } | undefined)?.error;
  const message = error?.message || "Please try again in a moment.";

  if (error?.code === "query_blocked") {
    return { title: "CaseIQ can't help with this question", message, canRetry: false };
  }
  if (status === 429) return { title: "You've reached the question limit", message, canRetry: true };
  if (status === 503) return { title: "No answer yet", message, canRetry: true };
  return { title: "Something went wrong", message, canRetry: true };
}

export const CONNECTION_ERROR: QueryError = {
  title: "Could not reach the server",
  message: "Check your connection and try again.",
  canRetry: true,
};
