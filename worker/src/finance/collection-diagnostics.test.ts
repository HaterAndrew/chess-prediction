import { afterEach, describe, expect, it, vi } from "vitest";
import { collectBatch } from "./collect";
import { ChessActionClient } from "./client";
import { OrderAcquisition } from "./order-cache";

vi.mock("./html", async importOriginal => ({
  ...await importOriginal<typeof import("./html")>(),
  tournamentOptions: async () => [{ id: "1", title: "2027 Example Open" }],
}));

const card = { family: "Example Open", year: 2027, status: "live", event_start: "2027-01-01", current_count: 0 };
const now = Date.parse("2026-12-10T22:00:00Z");
function fixture() {
  const values = new Map<string, string>();
  const kv = {
    get: async (key: string) => values.get(key) ?? null,
    put: vi.fn(async (key: string, value: string) => { values.set(key, value); }),
  };
  const client = new ChessActionClient();
  vi.spyOn(client, "resume").mockResolvedValue("synthetic options");
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  return { values, kv, client, log, env: { FINANCE_KV: kv as unknown as KVNamespace, CHESS_ACTION_COOKIE: "synthetic-session" } };
}
afterEach(() => vi.restoreAllMocks());

describe("finance collection diagnostics", () => {
  it("reports a missing session without starting a login", async () => {
    const f = fixture();
    expect(await collectBatch({ FINANCE_KV: f.env.FINANCE_KV }, [], now, f.client)).toEqual({ collected: 0, failed: 1 });
    expect(f.client.resume).not.toHaveBeenCalled();
    expect(f.log.mock.calls).toEqual([[JSON.stringify({ event: "finance_collection_blocked", reason: "source_session_required", resume: false })]]);
  });

  it.each([
    [new Error("source_login_expired"), "source_login_expired"],
    [new Error("synthetic-secret\nprivate-response"), "collection_failed"],
  ])("logs only an approved session failure code", async (error, reason) => {
    const f = fixture();
    vi.mocked(f.client.resume).mockRejectedValue(error);
    expect(await collectBatch(f.env, [], now, f.client)).toEqual({ collected: 0, failed: 1 });
    expect(f.log.mock.calls).toEqual([[JSON.stringify({ event: "finance_collection_blocked", reason, resume: false })]]);
  });

  it.each([
    [new Error("source_request_limit"), "source_request_limit"],
    [new Error("receipt_reconciliation_failed"), "receipt_reconciliation_failed"],
    [new Error("synthetic-secret\n{\"event\":\"forged\"}"), "collection_failed"],
    [{ message: "source_request_limit", secret: "synthetic-private-data" }, "collection_failed"],
  ])("reports an event failure without event identity or source payloads", async (error, reason) => {
    const f = fixture();
    vi.spyOn(f.client, "request").mockRejectedValue(error);
    expect(await collectBatch(f.env, [card], now, f.client)).toEqual({ collected: 0, failed: 1 });
    expect(f.log.mock.calls).toEqual([[JSON.stringify({ event: "finance_event_failed", reason, resume: false })]]);
    expect(JSON.parse(f.values.get("event_status:Example%20Open:2027")!)).toMatchObject({ ok: false, reason, resume: false });
  });

  it("reports a resumable event only after checkpoint and status persistence", async () => {
    const f = fixture();
    vi.spyOn(f.client, "request").mockRejectedValue(new Error("receipt_reconciliation_failed"));
    vi.spyOn(OrderAcquisition.prototype, "refreshAfterContradiction").mockReturnValue(true);
    const checkpoint = vi.spyOn(OrderAcquisition.prototype, "checkpoint").mockImplementation(async () => {
      expect(f.log).not.toHaveBeenCalled();
      expect(f.values.has("event_status:Example%20Open:2027")).toBe(false);
    });
    expect(await collectBatch(f.env, [card], now, f.client)).toEqual({ collected: 0, failed: 1 });
    expect(checkpoint).toHaveBeenCalledOnce();
    expect(f.log.mock.calls).toEqual([[JSON.stringify({ event: "finance_event_failed", reason: "receipt_reconciliation_failed", resume: true })]]);
    expect(JSON.parse(f.values.get("event_status:Example%20Open:2027")!)).toMatchObject({ resume: true });
  });

  it("propagates checkpoint failure without claiming resumability", async () => {
    const f = fixture();
    vi.spyOn(f.client, "request").mockRejectedValue(new Error("receipt_reconciliation_failed"));
    vi.spyOn(OrderAcquisition.prototype, "refreshAfterContradiction").mockReturnValue(true);
    vi.spyOn(OrderAcquisition.prototype, "checkpoint").mockRejectedValue(new Error("synthetic-storage-failure"));
    await expect(collectBatch(f.env, [card], now, f.client)).rejects.toThrow("synthetic-storage-failure");
    expect(f.log).not.toHaveBeenCalled();
    expect(f.values.has("event_status:Example%20Open:2027")).toBe(false);
  });

  it("propagates a rejected status write without claiming resumability", async () => {
    const f = fixture();
    vi.spyOn(f.client, "request").mockRejectedValue(new Error("receipt_reconciliation_failed"));
    vi.spyOn(OrderAcquisition.prototype, "refreshAfterContradiction").mockReturnValue(true);
    vi.spyOn(OrderAcquisition.prototype, "checkpoint").mockResolvedValue();
    f.kv.put.mockRejectedValue(new Error("synthetic-status-write-failure"));
    await expect(collectBatch(f.env, [card], now, f.client)).rejects.toThrow("synthetic-status-write-failure");
    expect(f.log).not.toHaveBeenCalled();
    expect(f.values.has("event_status:Example%20Open:2027")).toBe(false);
  });

  it("does not log a failure when no events are due", async () => {
    const f = fixture();
    expect(await collectBatch(f.env, [], now, f.client)).toEqual({ collected: 0, failed: 0 });
    expect(f.log).not.toHaveBeenCalled();
    expect(JSON.parse(f.values.get("collector:status")!)).toMatchObject({ ok: true, reason: null });
  });
});
