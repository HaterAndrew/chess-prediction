// Routing only (W1): the implementation lives in env / http / limits /
// agent / cca-proxy. entrylist_codes.mjs deliberately stays where the
// Python parity test pins it.
import Anthropic from "@anthropic-ai/sdk";

import { cachedFileId, loadData, runAgentLoop, type CachedData } from "./agent";
import type { AskRequest, Env } from "./env";
import { AskInputError, readAskRequest } from "./ask-request";
import { corsPreflight, isOriginAllowed, jsonResponse } from "./http";
import { checkDailyBudget, checkGlobalRateLimit, checkRateLimit, pricingFor, recordCost } from "./limits";
import { proxyCcaEntryList, proxyCcaTourList } from "./cca-proxy";
import { handleEntryValue, PRICE_PATH, priceRedirect } from "./value-route";

import { handleRegistrationFeed } from "./registration-feed";

export type { Env };

export default {
  // `ctx` is intentionally unused: cost is now recorded inline per turn (v3 S4)
  // rather than deferred through ctx.waitUntil after the loop finished.
  async fetch(request: Request, env: Env, _ctx: ExecutionContext): Promise<Response> {
    if (request.method === "OPTIONS") return corsPreflight(env, request);

    const url = new URL(request.url);
    if (url.pathname === "/health") {
      return jsonResponse({ ok: true, model: env.MODEL, file_id: cachedFileId() }, { status: 200 }, env, request);
    }
    if (url.pathname === "/registration-feed") return handleRegistrationFeed(env, request);
    if (url.pathname === "/cca-tourlist") {
      return proxyCcaTourList(env, request);
    }
    if (url.pathname === "/cca-entrylist" && request.method === "GET") {
      return proxyCcaEntryList(env, request);
    }
    if (url.pathname === "/entry-value") {
      return handleEntryValue(env, request);
    }
    if (url.pathname === PRICE_PATH) {
      return priceRedirect(request);
    }
    if (url.pathname !== "/ask" || request.method !== "POST") {
      return jsonResponse({ error: "Not found" }, { status: 404 }, env, request);
    }

    // Origin is checked before any work: a cross-site POST must not reach the
    // rate-limit write, the data load, or the model. See isOriginAllowed.
    if (!isOriginAllowed(env, request)) {
      return jsonResponse(
        { error: "forbidden_origin", message: "This endpoint does not serve that origin." },
        { status: 403 },
        env,
        request
      );
    }
    // Reject the CORS-safelisted content types outright. A cross-site POST can
    // only send text/plain, multipart/form-data or urlencoded without tripping
    // a preflight, so requiring JSON means a foreign page has to ask for
    // permission first — and be refused by the check above.
    const contentType = request.headers.get("Content-Type") ?? "";
    if (!contentType.toLowerCase().includes("application/json")) {
      return jsonResponse(
        { error: "bad_request", message: "Content-Type must be application/json." },
        { status: 415 },
        env,
        request
      );
    }

    try {
      const globalRl = await checkGlobalRateLimit(env);
      if (!globalRl.ok) {
        return jsonResponse(
          { error: "rate_limited", message: "The Ask tab is busy right now — try again shortly." },
          { status: 429, headers: { "Retry-After": String(globalRl.retryAfter ?? 60) } },
          env,
          request
        );
      }

      const ip = request.headers.get("cf-connecting-ip") ?? "unknown";
      const rl = await checkRateLimit(env, ip);
      if (!rl.ok) {
        return jsonResponse(
          { error: "rate_limited", message: "Too many questions in a short time — wait a minute." },
          { status: 429, headers: { "Retry-After": String(rl.retryAfter ?? 60) } },
          env,
          request
        );
      }

      const budget = await checkDailyBudget(env);
      if (!budget.ok) {
        return jsonResponse(
          {
            error: "daily_budget_exhausted",
            message: "Reached today's question limit — try again tomorrow.",
          },
          { status: 503 },
          env,
          request
        );
      }

    } catch {
      console.error(JSON.stringify({ event: "ask_failed", reason: "controls_unavailable" }));
      return jsonResponse(
        { error: "controls_unavailable", message: "Questions are temporarily unavailable. Try again shortly." },
        { status: 503 }, env, request
      );
    }

    let body: AskRequest;
    try {
      body = await readAskRequest(request);
    } catch (error) {
      if (!(error instanceof AskInputError)) throw error;
      return jsonResponse(
        { error: error.status === 413 ? "request_too_large" : "bad_request", message: error.message },
        { status: error.status }, env, request
      );
    }

    if (!env.ANTHROPIC_API_KEY) {
      return jsonResponse(
        {
          error: "no_api_key",
          message:
            "Worker has no ANTHROPIC_API_KEY configured. Set it via `wrangler secret put ANTHROPIC_API_KEY` (prod) or in `.dev.vars` (local).",
          fallback_search: body.question,
        },
        { status: 503 },
        env,
        request
      );
    }

    // The configured model must be priced before the first billed call. A
    // fallback model the server picks is priced after the fact (estimateCost).
    try {
      pricingFor(env.MODEL);
    } catch (e) {
      console.error((e as Error).message);
      return jsonResponse(
        { error: "model_unpriced", message: (e as Error).message, fallback_search: body.question },
        { status: 503 },
        env,
        request
      );
    }

    const client = new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });

    let cd: CachedData;
    try {
      cd = await loadData(env, client);
    } catch (e) {
      return jsonResponse(
        {
          error: "data_unavailable",
          message: `Could not load tournament data: ${(e as Error).message}`,
        },
        { status: 502 },
        env,
        request
      );
    }

    try {
      // v3 S4: bill each turn as it completes and stop as soon as the cap is
      // hit, rather than recording the whole request's cost afterwards via
      // waitUntil (which let a request run its full eight turns unbilled, and
      // left concurrent requests reading a counter nobody had updated yet).
      // Track this request's own charges locally as well as in KV. The ledger
      // is eventually consistent, so a charge written a moment ago may not be
      // listed yet; passing the running total to checkDailyBudget keeps the
      // per-turn stop exact for the request that is doing the spending.
      let spentThisRequest = 0;
      const result = await runAgentLoop(client, env.MODEL, body, cd, async (delta) => {
        await recordCost(env, delta);
        spentThisRequest += delta;
        const b = await checkDailyBudget(env, spentThisRequest);
        return b.ok;
      });
      return jsonResponse(
        {
          ...result,
          data_generated: cd.data.generated,
          file_mounted: !!cd.fileId,
        },
        { status: 200 },
        env,
        request
      );
    } catch (e) {
      const msg = (e as Error).message ?? "unknown";
      return jsonResponse(
        {
          error: "model_error",
          message: `Model call failed: ${msg}`,
          fallback_search: body.question,
        },
        { status: 502 },
        env,
        request
      );
    }
  },
};
