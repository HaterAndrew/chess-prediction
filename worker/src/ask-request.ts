import type { AskRequest } from "./env";

// Bound bytes before JSON decoding; Content-Length can be absent or incorrect.
export const MAX_ASK_BYTES = 1024 * 1024;

export class AskInputError extends Error {
  constructor(readonly status: 400 | 413) {
    super(status === 413 ? "Question request is too large." : "Provide a question and valid conversation history.");
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export async function readAskRequest(request: Request): Promise<AskRequest> {
  if (!request.body) throw new AskInputError(400);
  const reader = request.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: false });
  let bytes = 0;
  let text = "";
  let value: unknown;
  try {
    for (;;) {
      const { done, value: chunk } = await reader.read();
      if (done) break;
      bytes += chunk.byteLength;
      if (bytes > MAX_ASK_BYTES) throw new AskInputError(413);
      text += decoder.decode(chunk, { stream: true });
    }
    text += decoder.decode();
    value = JSON.parse(text);
  } catch (error) {
    // Cancellation failure must not mask the fixed, non-sensitive diagnostic.
    try { await reader.cancel(); } catch { /* the input stream has already failed */ }
    throw error instanceof AskInputError ? error : new AskInputError(400);
  } finally {
    reader.releaseLock();
  }
  if (!isRecord(value) || typeof value.question !== "string"
      || !value.question.trim() || value.question.length > 2000) throw new AskInputError(400);
  if (value.history !== undefined && (!Array.isArray(value.history)
      || !value.history.every(turn => isRecord(turn)
        && (turn.role === "user" || turn.role === "assistant")
        && typeof turn.content === "string"))) throw new AskInputError(400);
  return { question: value.question, history: value.history as AskRequest["history"] };
}
