# Vera Bot — magicpin AI Challenge Submission

**Submitter**: Vipul Singhania  
**Contact**: vipulswd2004@gmail.com  
**Model**: claude-sonnet-4-6 (temperature=0, deterministic)  
**Version**: 1.0.0

---

## Approach

### Core Architecture

A **4-context prompt composer** with trigger-aware routing, compulsion-lever selection, auto-reply detection, and intent-driven multi-turn handling.

```
[4 Contexts] → _build_user_prompt() → Claude (temp=0) → JSON output validator → response
```

### Key Design Decisions

**1. No separate routing layer for trigger kinds**  
Instead of hardcoded routing (research_digest → prompt A, perf_dip → prompt B), I inject all 4 context layers into a single rich prompt and let the LLM determine trigger relevance. This handles novel trigger kinds without code changes — important for the post-submission context injection test.

**2. Compulsion levers in the system prompt, not the message**  
The system prompt names all 8 levers from the brief and instructs the model to pick 1-2 per message. This keeps the composition layer clean and makes lever selection inspectable in the `rationale` field.

**3. Digest item resolution at compose time**  
When a trigger references a `top_item_id`, I resolve the full digest item (title, source, trial_n, patient_segment, summary) before the LLM sees it. This prevents the model from hallucinating research details — it can only cite what's in the context.

**4. Customer context gates `send_as`**  
`send_as = "merchant_on_behalf"` only fires when `trigger.scope == "customer"` AND a `CustomerContext` is present. Default is `"vera"`. This handles the post-submission customer context injection cleanly.

**5. Multi-turn via `respond()` with intent + auto-reply detection**  
- Intent classified: `accept | join_intent | decline | question | neutral`
- Auto-reply detected via regex on 6 common Indian WhatsApp Business patterns
- After 2 auto-reply detections: graceful exit (matches production Vera's Pattern B from brief)
- On `accept`/`join_intent`: moves to action immediately, no re-qualifying questions (fixes production Vera's Pattern D failure)

### What Additional Context Would Have Helped

1. **Conversation recency signal** — knowing whether the merchant has been active in the last 24h vs cold-start changes the template-vs-freeform decision significantly
2. **Merchant language signal per-turn** — the `languages` field gives preferences but not actual per-message code-mix patterns; real utterance history would improve language calibration
3. **Suppression history** — knowing which suppression keys have already fired (across sessions) would prevent re-sending digest items a merchant already received
4. **Slot availability for booking triggers** — T03 (recall_due) and T17 (trial_followup) would be sharper with real slot data; I used plausible hardcoded slots

---

## Anti-patterns avoided

- No "I hope you're doing well" preambles
- No generic "10% off" offers — always service+price from the catalog
- No multiple CTAs in one message
- No hallucinated research (only cite digest items present in context)
- No re-introduction after first message
- No re-qualifying after explicit merchant accept intent

---

## Running the server

```bash
pip install fastapi uvicorn anthropic

# Set your API key
export ANTHROPIC_API_KEY=sk-...

# Start server
python server.py              # default port 8000
PORT=9000 python server.py    # custom port
```

The server exposes:
- `POST /v1/context` — receive context pushes (idempotent by version)
- `POST /v1/tick` — periodic wake-up, bot decides proactive messages
- `POST /v1/reply` — receive merchant/customer reply, return next move
- `GET /v1/healthz` — liveness probe
- `GET /v1/metadata` — bot identity

All endpoints return JSON. The bot maintains context in memory (no DB required). For the judge harness's test window, memory persistence is sufficient.

---

## Files

| File | Purpose |
|---|---|
| `bot.py` | Core `compose()` and `respond()` functions |
| `server.py` | FastAPI HTTP server, all 5 endpoints |
| `submission.jsonl` | 25 pre-composed messages (one per trigger in dataset) |
| `dataset/` | Challenge dataset (categories, merchants, customers, triggers) |
| `generate_submission.py` | Script to regenerate submission.jsonl (requires API key) |
