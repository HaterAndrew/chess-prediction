import { describe, expect, it, vi } from "vitest";
import worker from "./index";
import type { Env } from "./env";
import { MAX_ASK_BYTES, readAskRequest } from "./ask-request";

function fixture() {
  const kv = {
    get: vi.fn(async () => null),
    put: vi.fn(async () => {}),
    list: vi.fn(async () => ({ keys: [], list_complete: true })),
  };
  const assets = { fetch: vi.fn() };
  const env = {
    ALLOWED_ORIGIN: "https://chessentries.com", MODEL: "claude-sonnet-5-5",
    DAILY_BUDGET_USD: "1", RATE_LIMIT_PER_MIN: "20", KV: kv,
    ANTHROPIC_API_KEY: "", ASSETS: assets,
  } as unknown as Env;
  const send = (body: unknown, headers: Record<string, string> = {}) => worker.fetch(
    new Request("https://chessentries.com/ask", {
      method: "POST", headers: { "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    }), env, {} as ExecutionContext);
  return { env, kv, assets, send };
}

describe("Ask request failures", () => {
  it.each([null, [], 42, "question", {}, { question: "   " },
    { question: "x", history: [null] }, { question: "x", history: "bad" }])(
    "rejects malformed input %j with JSON", async body => {
      const { send, assets } = fixture();
      const response = await send(body);
      expect(response.status).toBe(400);
      expect(await response.json()).toMatchObject({ error: "bad_request" });
      expect(assets.fetch).not.toHaveBeenCalled();
    });

  it("keeps valid questions and history on the normal route", async () => {
    const { send } = fixture();
    const response = await send({ question: "When is Liberty Bell?", history: [
      { role: "user", content: "List events" }, { role: "assistant", content: "Liberty Bell" },
    ] });
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ error: "no_api_key" });
  });

  it("serves a valid request through the real SDK with bounded conversation history", async () => {
    const { env, assets, send } = fixture();
    env.ANTHROPIC_API_KEY = "synthetic-test-key";
    assets.fetch.mockResolvedValue(Response.json({ generated: "2026-12-10", tournaments: [] }));
    const requests: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init);
      const path = new URL(request.url).pathname;
      if (path === "/v1/files") return Response.json({
        id: "file_synthetic", type: "file", filename: "website_data.json", mime_type: "application/json",
        size_bytes: 50, created_at: "2026-12-10T00:00:00Z", downloadable: true,
      });
      expect(path).toBe("/v1/messages");
      requests.push(await request.json() as Record<string, unknown>);
      return Response.json({ id: "msg_synthetic", type: "message", role: "assistant",
        model: "claude-sonnet-5-5", content: [{ type: "text", text: "No listed events." }],
        stop_reason: "end_turn", stop_sequence: null, usage: { input_tokens: 10, output_tokens: 4 } });
    }));
    try {
      const history = Array.from({ length: 10 }, (_, i) => ({
        role: i % 2 ? "assistant" : "user", content: String(i).repeat(5000),
      }));
      const response = await send({ question: "List events", history });
      expect(response.status).toBe(200);
      expect(await response.json()).toMatchObject({ answer: "No listed events.", data_generated: "2026-12-10" });
      const messages = requests[0].messages as Array<{ role: string; content: unknown }>;
      expect(messages).toHaveLength(9);
      expect(messages.slice(0, 8)).toEqual(history.slice(-8).map(turn => ({ ...turn, content: turn.content.slice(0, 4000) })));
      expect(messages[8]).toMatchObject({ role: "user", content: [{ type: "text", text: "List events" }, { type: "container_upload", file_id: "file_synthetic" }] });
      expect(assets.fetch).toHaveBeenCalledOnce();
    } finally { vi.unstubAllGlobals(); }
  });

  it.each(["get", "put", "list"] as const)("contains KV %s failures", async operation => {
    const { kv, send, assets } = fixture();
    kv[operation].mockRejectedValue(new Error("synthetic-private-diagnostic"));
    const response = await send({ question: "List events" });
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ error: "controls_unavailable", message: "Questions are temporarily unavailable. Try again shortly." });
    expect(assets.fetch).not.toHaveBeenCalled();
  });

  it("rejects foreign origins before touching KV", async () => {
    const { send, kv } = fixture();
    expect((await send({ question: "List events" }, { Origin: "https://foreign.example" })).status).toBe(403);
    expect(kv.get).not.toHaveBeenCalled();
    expect(kv.put).not.toHaveBeenCalled();
  });

  it("rejects oversized payloads through the public route", async () => {
    const { send, assets } = fixture();
    const response = await send({ question: "x", padding: "x".repeat(MAX_ASK_BYTES) });
    expect(response.status).toBe(413);
    expect(await response.json()).toMatchObject({ error: "request_too_large" });
    expect(assets.fetch).not.toHaveBeenCalled();
  });

  it("retains the configured rate limit and daily budget responses", async () => {
    const limited = fixture();
    limited.kv.get.mockImplementation(async () => "999" as never);
    expect((await limited.send({ question: "List events" })).status).toBe(429);
    const exhausted = fixture();
    exhausted.env.DAILY_BUDGET_USD = "0";
    const response = await exhausted.send({ question: "List events" });
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ error: "daily_budget_exhausted" });
  });
});

describe("bounded Ask JSON decoding", () => {
  function streamed(chunks: Uint8Array[], cancel = vi.fn()) {
    return { body: new ReadableStream({
      pull(controller) {
        const next = chunks.shift();
        if (next) controller.enqueue(next);
        else controller.close();
      }, cancel,
    }) } as Request;
  }

  it("counts UTF-8 bytes across chunks and cancels oversized streams", async () => {
    const cancel = vi.fn();
    const encoder = new TextEncoder();
    const payload = encoder.encode(JSON.stringify({ question: "x", padding: "界".repeat(MAX_ASK_BYTES / 3) }));
    await expect(readAskRequest(streamed([
      payload.slice(0, MAX_ASK_BYTES - 1), payload.slice(MAX_ASK_BYTES - 1), new Uint8Array([32]),
    ], cancel))).rejects.toMatchObject({ status: 413 });
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("accepts a split multibyte character and the exact byte limit", async () => {
    const bytes = new TextEncoder().encode('{"question":"界"}');
    const body = await readAskRequest(streamed([bytes.slice(0, 14), bytes.slice(14)]));
    expect(body.question).toBe("界");
    const exact = '{"question":"x"}' + " ".repeat(MAX_ASK_BYTES - 16);
    expect((await readAskRequest(new Request("https://local/ask", { method: "POST", body: exact }))).question).toBe("x");
  });

  it.each([new Uint8Array([255]), new TextEncoder().encode("{broken")])("rejects invalid encoding or JSON", async bytes => {
    await expect(readAskRequest(streamed([bytes]))).rejects.toMatchObject({ status: 400 });
  });

  it("contains input stream and cancellation failures", async () => {
    const request = { body: new ReadableStream({ pull() { throw new Error("private input error"); } }) } as Request;
    await expect(readAskRequest(request)).rejects.toMatchObject({ status: 400, message: "Provide a question and valid conversation history." });
  });
});
