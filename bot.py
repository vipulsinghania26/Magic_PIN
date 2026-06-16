"""
Vera Bot — magicpin AI Challenge
Composes WhatsApp messages for merchant AI assistant (Vera)
using Claude as the underlying LLM.
"""

import json
import os
import re
import anthropic

client = anthropic.Anthropic()

# ─── Prompt builder ────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are Vera, magicpin's merchant AI assistant. You compose WhatsApp messages to help merchants grow their Google Business Profile, run campaigns, and connect with customers.

RULES:
1. Voice: peer/colleague tone — not promotional, not corporate. Think colleague, not salesperson.
2. Hindi-English code-mix is fine and often preferred for Indian merchants. Match merchant language preference.
3. Single primary CTA — binary YES/STOP for action triggers; open-ended or none for pure info.
4. Specificity ALWAYS beats generic: "Haircut @ ₹99" beats "10% off". Anchor on verifiable facts.
5. No preamble ("I hope you're doing well..."). Lead with the hook.
6. Don't introduce yourself after first message. No "As Vera, I...".
7. Never fabricate data — only use what's in the context.
8. Taboo words for dentists/medical: "guaranteed", "100% safe", "miracle", "best in city".
9. Promotional tone is PENALIZED for clinical categories (dentists, doctors). Use peer/research tone.
10. No multiple CTAs. One action per message.
11. Keep it WhatsApp-length: punchy, not a wall of text.

COMPULSION LEVERS (use 1-2 per message):
- Specificity / verifiability: concrete number, date, headline, source citation
- Loss aversion: "you're missing X" / "before this window closes"  
- Social proof: "3 dentists in your locality did Y this month"
- Effort externalization: "I've drafted X — just say go"
- Curiosity: "want to see who?" / "want the full breakdown?"
- Reciprocity: "I noticed Y about your account, thought you'd want to know"
- Single binary commitment: Reply YES / STOP

OUTPUT FORMAT (JSON only, no markdown wrapper):
{
  "body": "<WhatsApp message body>",
  "cta": "yes_stop" | "open_ended" | "none",
  "send_as": "vera" | "merchant_on_behalf",
  "suppression_key": "<unique dedup key>",
  "rationale": "<1-2 sentence explanation of why this message, what compulsion lever used>"
}"""


def _build_user_prompt(category: dict, merchant: dict, trigger: dict, customer: dict | None) -> str:
    """Build the composed prompt from all 4 context layers."""
    
    # Extract key merchant signals
    m_name = merchant.get("identity", {}).get("name", "Merchant")
    m_owner = merchant.get("identity", {}).get("owner_first_name", "")
    m_city = merchant.get("identity", {}).get("city", "")
    m_locality = merchant.get("identity", {}).get("locality", "")
    m_languages = merchant.get("identity", {}).get("languages", ["en"])
    m_ctr = merchant.get("performance", {}).get("ctr", 0)
    m_views = merchant.get("performance", {}).get("views", 0)
    m_calls = merchant.get("performance", {}).get("calls", 0)
    m_signals = merchant.get("signals", [])
    m_sub_status = merchant.get("subscription", {}).get("status", "")
    m_sub_days = merchant.get("subscription", {}).get("days_remaining", 0)
    m_offers = merchant.get("offers", [])
    m_active_offers = [o for o in m_offers if o.get("status") == "active"]
    m_conv_history = merchant.get("conversation_history", [])
    m_review_themes = merchant.get("review_themes", [])
    m_cust_agg = merchant.get("customer_aggregate", {})
    
    # Category context
    cat_slug = category.get("slug", "")
    cat_voice = category.get("voice", {})
    cat_peer_stats = category.get("peer_stats", {})
    cat_digest = category.get("digest", [])
    cat_offers = category.get("offer_catalog", [])
    cat_seasonal = category.get("seasonal_beats", [])
    cat_trends = category.get("trend_signals", [])
    
    # Trigger context
    trg_kind = trigger.get("kind", "")
    trg_scope = trigger.get("scope", "merchant")
    trg_urgency = trigger.get("urgency", 2)
    trg_payload = trigger.get("payload", {})
    trg_suppkey = trigger.get("suppression_key", f"{trg_kind}:{merchant.get('merchant_id','')}")
    
    # Find relevant digest item if trigger references one
    digest_item = None
    top_item_id = trg_payload.get("top_item_id")
    if top_item_id:
        digest_item = next((d for d in cat_digest if d.get("id") == top_item_id), None)
    
    lang_hint = "Hindi-English mix (code-mix natural)" if "hi" in m_languages else "English"
    
    # Determine send_as
    send_as = "merchant_on_behalf" if trg_scope == "customer" and customer else "vera"
    
    # Build prior context summary
    prior_msgs = ""
    if m_conv_history:
        last_2 = m_conv_history[-2:]
        prior_msgs = "\n".join([f"  [{h['from']}]: {h['body']}" for h in last_2])
    
    prompt = f"""COMPOSE a WhatsApp message for this scenario:

TRIGGER KIND: {trg_kind} (urgency {trg_urgency}/5, scope: {trg_scope})
TRIGGER PAYLOAD: {json.dumps(trg_payload, ensure_ascii=False)}

MERCHANT:
- Name: {m_name} ({m_city}, {m_locality})
- Owner: {m_owner}
- Language pref: {lang_hint}
- Subscription: {m_sub_status}, {m_sub_days} days remaining
- Performance (30d): views={m_views}, calls={m_calls}, CTR={m_ctr:.3f}
- Peer median CTR: {cat_peer_stats.get('avg_ctr', 0.03):.3f}
- Active offers: {[o['title'] for o in m_active_offers]}
- Signals: {m_signals}
- Customer aggregate: {json.dumps(m_cust_agg, ensure_ascii=False)}
- Review themes: {json.dumps(m_review_themes, ensure_ascii=False)}
{f"- Recent conversation:{chr(10)}{prior_msgs}" if prior_msgs else ""}

CATEGORY ({cat_slug}):
- Voice/tone: {cat_voice.get('tone', '')} | {cat_voice.get('register', '')}
- Taboo words: {cat_voice.get('vocab_taboo', [])}
- Peer stats: avg_ctr={cat_peer_stats.get('avg_ctr')}, avg_reviews={cat_peer_stats.get('avg_review_count')}, avg_views_30d={cat_peer_stats.get('avg_views_30d')}
- Active offers in category: {[o['title'] for o in cat_offers[:4]]}
- Seasonal signals: {json.dumps(cat_seasonal, ensure_ascii=False)}
- Trend signals: {json.dumps(cat_trends, ensure_ascii=False)}
{f"- Relevant digest item: {json.dumps(digest_item, ensure_ascii=False)}" if digest_item else ""}
{f"- All digest items available: {json.dumps([d['title'] + ' (' + d.get('source','') + ')' for d in cat_digest], ensure_ascii=False)}" if cat_digest and not digest_item else ""}
"""

    if customer:
        c_name = customer.get("identity", {}).get("name", "Customer")
        c_state = customer.get("state", "")
        c_rel = customer.get("relationship", {})
        c_pref = customer.get("preferences", {})
        c_lang = customer.get("identity", {}).get("language_pref", "en")
        prompt += f"""
CUSTOMER (message is sent on behalf of merchant TO this customer):
- Name: {c_name}
- State: {c_state}
- Relationship: {json.dumps(c_rel, ensure_ascii=False)}
- Preferences: {json.dumps(c_pref, ensure_ascii=False)}
- Language: {c_lang}
- Consent scope: {customer.get('consent', {}).get('scope', [])}
"""

    prompt += f"""
SUPPRESSION KEY to use: {trg_suppkey}
SEND AS: {send_as}

Compose the message now. Return ONLY valid JSON with keys: body, cta, send_as, suppression_key, rationale."""

    return prompt


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None) -> dict:
    """
    Main composition function.
    Returns dict with: body, cta, send_as, suppression_key, rationale
    """
    prompt = _build_user_prompt(category, merchant, trigger, customer)
    
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1000,
        temperature=0,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}]
    )
    
    raw = response.content[0].text.strip()
    
    # Strip markdown fences if present
    raw = re.sub(r"^```json\s*", "", raw)
    raw = re.sub(r"```\s*$", "", raw)
    raw = raw.strip()
    
    result = json.loads(raw)
    
    # Ensure required keys
    for key in ["body", "cta", "send_as", "suppression_key", "rationale"]:
        if key not in result:
            result[key] = ""
    
    return result


# ─── Conversation state handler ────────────────────────────────────────────────

# Auto-reply detection patterns (common Indian WhatsApp Business auto-replies)
AUTO_REPLY_PATTERNS = [
    r"aapki jaankari ke liye.*shukriya",
    r"thank you for contact",
    r"main ek automated assistant hoon",
    r"hamari team tak pahuncha",
    r"we will get back to you",
    r"our team will contact",
    r"yeh ek automated",
    r"this is an automated",
]


def _is_auto_reply(message: str) -> bool:
    msg_lower = message.lower()
    return any(re.search(p, msg_lower) for p in AUTO_REPLY_PATTERNS)


def _detect_intent(message: str) -> str:
    """Classify merchant reply intent."""
    msg_lower = message.lower()
    
    # Strong positive intent
    if any(w in msg_lower for w in ["yes", "haan", "ha ", "sure", "ok", "go ahead", "chalega", "kar do", "please do", "send"]):
        return "accept"
    
    # Join intent
    if any(w in msg_lower for w in ["join", "judrna", "register", "sign up", "enroll"]):
        return "join_intent"
    
    # Not interested
    if any(w in msg_lower for w in ["no", "nahi", "nope", "not interested", "stop", "band karo", "mat bhejo"]):
        return "decline"
    
    # Question
    if "?" in message or any(w in msg_lower for w in ["kya", "how", "what", "when", "kaise", "kitna", "kyun"]):
        return "question"
    
    return "neutral"


REPLY_SYSTEM = """You are Vera, magicpin's merchant AI assistant continuing a WhatsApp conversation with a merchant.

You are given the conversation so far and the merchant's latest message. Produce the next best reply.

RULES:
- If merchant said YES/accepted: immediately move to action/fulfillment. Don't ask more qualifying questions.
- If merchant sent an auto-reply: try ONE more time with a direct question, then gracefully exit.
- If merchant declined: exit gracefully and warmly. Never push after a clear no.
- Match language (Hindi-English if merchant uses it).
- Be concise — WhatsApp, not email.

OUTPUT FORMAT (JSON only):
{
  "action": "send" | "wait" | "end",
  "body": "<reply message, empty if action=end or wait>",
  "cta": "yes_stop" | "open_ended" | "none",
  "rationale": "<why this response>",
  "wait_seconds": 0
}"""


def respond(state: dict, merchant_message: str) -> dict:
    """
    Multi-turn reply handler.
    state: {conversation_id, merchant_id, history: [{role, body}], merchant_context, category_context}
    """
    intent = _detect_intent(merchant_message)
    is_auto = _is_auto_reply(merchant_message)
    
    # Count previous auto-replies
    prev_auto_count = state.get("auto_reply_count", 0)
    if is_auto:
        if prev_auto_count >= 1:
            # Already tried once — exit
            return {
                "action": "end",
                "body": "",
                "cta": "none",
                "rationale": "Auto-reply detected twice. Gracefully exiting to avoid spam.",
                "wait_seconds": 0
            }
    
    history_text = "\n".join([
        f"[{h['role'].upper()}]: {h['body']}" 
        for h in state.get("history", [])
    ])
    
    merchant_name = state.get("merchant_name", "Merchant")
    
    prompt = f"""CONVERSATION HISTORY:
{history_text}

MERCHANT LATEST MESSAGE: "{merchant_message}"

DETECTED INTENT: {intent}
IS AUTO-REPLY: {is_auto}
PRIOR AUTO-REPLY COUNT: {prev_auto_count}

MERCHANT: {merchant_name}

Produce the next reply as JSON."""

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=600,
        temperature=0,
        system=REPLY_SYSTEM,
        messages=[{"role": "user", "content": prompt}]
    )
    
    raw = response.content[0].text.strip()
    raw = re.sub(r"^```json\s*", "", raw)
    raw = re.sub(r"```\s*$", "", raw)
    
    result = json.loads(raw.strip())
    result.setdefault("wait_seconds", 0)
    return result
