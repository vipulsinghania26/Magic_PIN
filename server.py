"""
Vera Bot — HTTP Server
Implements all 5 endpoints required by the magicpin challenge harness:
  POST /v1/context
  POST /v1/tick
  POST /v1/reply
  GET  /v1/healthz
  GET  /v1/metadata
"""

import os
import time
import uuid
from datetime import datetime, timezone
from typing import Optional
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import bot

# ─── In-memory store ────────────────────────────────────────────────────────────

START_TIME = time.time()

# Context store: {scope: {context_id: {version, payload}}}
context_store: dict[str, dict] = {
    "category": {},
    "merchant": {},
    "customer": {},
    "trigger": {},
}

# Conversation store: {conv_id: {merchant_id, customer_id, history, auto_reply_count}}
conversations: dict[str, dict] = {}

# Suppression set — keys already sent
suppression_sent: set[str] = set()

# ─── App ────────────────────────────────────────────────────────────────────────

app = FastAPI(title="Vera Bot", version="1.0.0")


# ─── Schemas ────────────────────────────────────────────────────────────────────

class ContextPush(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: dict
    delivered_at: str


class TickRequest(BaseModel):
    now: str
    available_triggers: list[str]


class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str] = None
    from_role: str
    message: str
    received_at: str
    turn_number: int


# ─── Helpers ────────────────────────────────────────────────────────────────────

def _get_context(scope: str, context_id: str) -> Optional[dict]:
    bucket = context_store.get(scope, {})
    entry = bucket.get(context_id)
    return entry["payload"] if entry else None


def _resolve_merchant_category(merchant: dict) -> Optional[dict]:
    cat_slug = merchant.get("category_slug")
    if not cat_slug:
        return None
    # Try direct lookup
    cat = _get_context("category", cat_slug)
    if cat:
        return cat
    # Fallback: search all categories
    for cid, entry in context_store["category"].items():
        if entry["payload"].get("slug") == cat_slug:
            return entry["payload"]
    return None


# ─── Endpoints ──────────────────────────────────────────────────────────────────

@app.post("/v1/context")
async def receive_context(body: ContextPush):
    scope = body.scope
    if scope not in context_store:
        return JSONResponse(status_code=400, content={
            "accepted": False,
            "reason": "invalid_scope",
            "details": f"Unknown scope '{scope}'. Valid: category, merchant, customer, trigger"
        })
    
    existing = context_store[scope].get(body.context_id)
    
    # Version conflict — we have a higher version
    if existing and existing["version"] > body.version:
        return JSONResponse(status_code=409, content={
            "accepted": False,
            "reason": "stale_version",
            "current_version": existing["version"]
        })
    
    # Idempotent — same version already stored
    if existing and existing["version"] == body.version:
        ack_id = f"ack_{uuid.uuid4().hex[:8]}"
        return {"accepted": True, "ack_id": ack_id, "stored_at": datetime.now(timezone.utc).isoformat()}
    
    # Store
    context_store[scope][body.context_id] = {
        "version": body.version,
        "payload": body.payload
    }
    
    ack_id = f"ack_{uuid.uuid4().hex[:8]}"
    return {
        "accepted": True,
        "ack_id": ack_id,
        "stored_at": datetime.now(timezone.utc).isoformat()
    }


@app.post("/v1/tick")
async def tick(body: TickRequest):
    """Periodic wake-up — bot decides which proactive messages to send."""
    actions = []
    
    for trigger_id in body.available_triggers:
        trigger = _get_context("trigger", trigger_id)
        if not trigger:
            continue
        
        # Check suppression
        sup_key = trigger.get("suppression_key", trigger_id)
        if sup_key in suppression_sent:
            continue
        
        # Check expiry
        expires_at = trigger.get("expires_at")
        if expires_at:
            try:
                exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                now_dt = datetime.fromisoformat(body.now.replace("Z", "+00:00"))
                if now_dt > exp:
                    continue
            except Exception:
                pass
        
        # Resolve merchant
        merchant_id = trigger.get("merchant_id") or trigger.get("payload", {}).get("merchant_id")
        if not merchant_id:
            continue
        
        merchant = _get_context("merchant", merchant_id)
        if not merchant:
            continue
        
        category = _resolve_merchant_category(merchant)
        if not category:
            continue
        
        # Resolve customer if applicable
        customer_id = trigger.get("customer_id")
        customer = _get_context("customer", customer_id) if customer_id else None
        
        # Compose
        try:
            result = bot.compose(category, merchant, trigger, customer)
        except Exception as e:
            continue
        
        # Record suppression
        suppression_sent.add(sup_key)
        
        # Create conversation
        conv_id = f"conv_{uuid.uuid4().hex[:8]}"
        conversations[conv_id] = {
            "merchant_id": merchant_id,
            "customer_id": customer_id,
            "merchant_name": merchant.get("identity", {}).get("name", "Merchant"),
            "history": [{"role": "vera", "body": result["body"]}],
            "auto_reply_count": 0,
            "category": category,
            "merchant": merchant,
        }
        
        action_item = {
            "conversation_id": conv_id,
            "merchant_id": merchant_id,
            "customer_id": customer_id,
            "send_as": result.get("send_as", "vera"),
            "trigger_id": trigger_id,
            "template_name": f"vera_{trigger.get('kind', 'general')}_v1",
            "template_params": [
                merchant.get("identity", {}).get("owner_first_name", ""),
                trigger.get("kind", ""),
            ],
            "body": result["body"],
            "cta": result.get("cta", "open_ended"),
            "suppression_key": sup_key,
            "rationale": result.get("rationale", "")
        }
        actions.append(action_item)
    
    return {"actions": actions}


@app.post("/v1/reply")
async def reply(body: ReplyRequest):
    """Receive merchant/customer reply; produce next move."""
    conv = conversations.get(body.conversation_id)
    
    if not conv:
        # Unknown conversation — still try to respond gracefully
        return {
            "action": "end",
            "rationale": "Unknown conversation_id. Gracefully exiting.",
            "body": "",
            "cta": "none"
        }
    
    # Append incoming message
    conv["history"].append({"role": body.from_role, "body": body.message})
    
    # Check auto-reply
    is_auto = bot._is_auto_reply(body.message)
    if is_auto:
        conv["auto_reply_count"] = conv.get("auto_reply_count", 0) + 1
    
    # Build state for respond()
    state = {
        "conversation_id": body.conversation_id,
        "merchant_id": body.merchant_id,
        "merchant_name": conv.get("merchant_name", "Merchant"),
        "history": conv["history"],
        "auto_reply_count": conv.get("auto_reply_count", 0),
    }
    
    result = bot.respond(state, body.message)
    
    # Append bot reply to history if sending
    if result.get("action") == "send" and result.get("body"):
        conv["history"].append({"role": "vera", "body": result["body"]})
    
    # Clean up response shape
    response = {
        "action": result.get("action", "end"),
        "rationale": result.get("rationale", "")
    }
    if result.get("action") == "send":
        response["body"] = result.get("body", "")
        response["cta"] = result.get("cta", "open_ended")
    elif result.get("action") == "wait":
        response["wait_seconds"] = result.get("wait_seconds", 1800)
    
    return response


@app.get("/v1/healthz")
async def healthz():
    return {
        "status": "ok",
        "uptime_seconds": int(time.time() - START_TIME),
        "contexts_loaded": {
            scope: len(ids) for scope, ids in context_store.items()
        }
    }


@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": "Vipul Singhania",
        "team_members": ["Vipul Singhania"],
        "model": "claude-sonnet-4-6",
        "approach": "4-context prompt composer with trigger routing, compulsion-lever selection, auto-reply detection, intent-driven multi-turn handling",
        "contact_email": "vipulswd2004@gmail.com",
        "version": "1.0.0",
        "submitted_at": datetime.now(timezone.utc).isoformat()
    }


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
