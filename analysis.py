"""
Analysis core — the Diligence pattern retargeted to oil.

For a piece of news it produces an honest read:
  - bull case and bear case argued from the SAME headline
  - a reconciler that says where they genuinely disagree
  - a confidence score (and the humility to say "no clear edge")
  - scheduled-vs-surprise tagging (are you already too late?)

Engine order: Groq (free LLM) -> Anthropic -> transparent lexicon fallback.
The lexicon ALWAYS runs as a cross-check: if it disagrees with the LLM,
confidence is lowered and the alert is flagged. Guardrails throughout against
misread / unverified / hallucinated signals.
"""

import re
import datetime as dt
import json
import config

_URL_RE = re.compile(r"https?://\S+", re.I)


def _sanitize(read):
    """Content guardrail: strip any URLs from generated text (so nothing can
    smuggle an ad / competitor link / malicious URL into a broadcast) and cap
    field length. Applies to every engine's output."""
    for k in ("direction", "bull_case", "bear_case", "disagreement"):
        v = _URL_RE.sub("[link removed]", str(read.get(k, "")))
        read[k] = v.strip()[:config.LLM_FIELD_MAXLEN]
    return read

# --- Lexicon fallback (no API needed) --------------------------------------
BULLISH_TERMS = [
    "cut", "cuts", "shortage", "supply disruption", "sanctions", "attack",
    "outage", "draw", "drawdown", "deficit", "tension", "conflict", "halt",
    "force majeure", "stronger demand", "beats", "surge", "spike", "rally",
    "embargo", "export ban", "blockade", "strike", "sabotage", "war",
    "disruption", "tightens", "tightening", "curbs", "blast", "fire",
    "hurricane", "freeze", "escalation", "missile", "drone strike",
]
BEARISH_TERMS = [
    "build", "buildup", "glut", "oversupply", "surplus", "increase output",
    "raise production", "boost output", "weak demand", "recession", "slowdown",
    "ceasefire", "deal", "resume", "restart", "ramp up", "plunge", "slump",
    "truce", "agreement", "returns", "restored", "easing", "ease", "waiver",
    "demand destruction", "record output", "ramps", "lifts ban", "peace",
]

# Guardrail vocab: words that REVERSE meaning, and words that signal the
# news is unverified / speculative (so we should trust it less).
NEGATION_TERMS = [
    "denies", "deny", "denied", "rules out", "ruled out", "fails to",
    "failed to", "won't", "will not", "scraps", "scrapped", "rejects",
    "rejected", "delays", "delayed", "postpones", "postponed", "no deal",
    "not cut", "without", "halts talks", "calls off", "abandons",
]
HEDGE_TERMS = [
    "reportedly", "sources say", "rumor", "rumour", "speculation",
    "speculate", "could", "may ", "might", "in talks", "considering",
    "weighs", "mulls", "alleged", "unconfirmed", "expected to", "plans to",
    "proposal", "eyes ", "is said to", "reports suggest",
]


def tag_schedule(now=None):
    """Is a scheduled report imminent or just past? Returns a list of notes."""
    now = now or dt.datetime.now(dt.timezone.utc)
    notes = []
    for ev in config.SCHEDULED_EVENTS:
        # next occurrence this week
        days_ahead = (ev["weekday"] - now.weekday()) % 7
        ev_time = (now + dt.timedelta(days=days_ahead)).replace(
            hour=ev["utc_hour"], minute=ev["utc_min"], second=0, microsecond=0
        )
        delta_min = (ev_time - now).total_seconds() / 60
        if -90 <= delta_min <= 90:
            when = "just released" if delta_min < 0 else f"in {int(delta_min)} min"
            notes.append(f"{ev['name']} {when} (SCHEDULED — market likely already moving)")
        elif 0 < delta_min <= 24 * 60:
            notes.append(f"{ev['name']} upcoming in {int(delta_min/60)}h")
    return notes


def is_opec_event(title):
    low = title.lower()
    return "opec" in low and any(
        w in low for w in ["meeting", "decision", "cut", "quota", "production", "agree"]
    )


# Terms that mean THIS headline is the actual scheduled report landing
# (not merely that a report is due soon on the calendar).
SCHEDULED_HEADLINE_TERMS = [
    "eia", "petroleum status", "inventory", "inventories", "crude stock",
    "rig count", "baker hughes", "api crude", "weekly crude",
]


def is_scheduled_headline(title):
    """True if the headline itself is about a scheduled report (EIA/API/rigs)."""
    low = title.lower()
    return any(t in low for t in SCHEDULED_HEADLINE_TERMS)


def source_tier(source, title=""):
    """Guardrail: 'high' for known wire/official sources, else 'standard'."""
    blob = (str(source) + " " + str(title)).lower()
    return "high" if any(t in blob for t in config.HIGH_TRUST_SOURCES) else "standard"


def _dir_sign(direction):
    """+1 bullish, -1 bearish, 0 neutral/unclear — for the cross-check."""
    d = str(direction).upper()
    if "BULL" in d:
        return 1
    if "BEAR" in d:
        return -1
    return 0


def lexicon_read(title):
    low = title.lower()
    bull = sum(1 for t in BULLISH_TERMS if t in low)
    bear = sum(1 for t in BEARISH_TERMS if t in low)

    # Guardrail 1 — negation/reversal: "OPEC DENIES cut" must not read bullish.
    negated = any(t in low for t in NEGATION_TERMS)
    if negated:
        bull, bear = bear, bull  # flip the directional sense

    # Guardrail 2 — hedge/rumor: unverified news is trusted less + flagged.
    hedged = any(t in low for t in HEDGE_TERMS)

    if bull == bear:
        direction = "NEUTRAL / UNCLEAR"
        strength = 0.2 if (bull or bear) else 0.0
    elif bull > bear:
        direction, strength = "BULLISH (price up)", min(1.0, 0.4 + 0.2 * (bull - bear))
    else:
        direction, strength = "BEARISH (price down)", min(1.0, 0.4 + 0.2 * (bear - bull))

    notes = []
    if negated:
        notes.append("negation detected — direction reversed")
    if hedged:
        strength *= 0.6
        notes.append("hedged/unverified language — confidence reduced")

    # Guardrail 3 — a keyword count is coarse; never let it claim HIGH confidence.
    strength = round(min(strength, 0.55), 2)

    note = "Lexicon read only — low confidence by design."
    if notes:
        note += " (" + "; ".join(notes) + ")"

    return {
        "direction": direction,
        "strength": strength,
        "bull_case": f"Bullish terms detected: {bull}." if bull else "No clear bullish driver.",
        "bear_case": f"Bearish terms detected: {bear}." if bear else "No clear bearish driver.",
        "disagreement": note,
        "engine": "lexicon",
        "unconfirmed": bool(hedged),
    }


_LLM_SYSTEM = (
    "You are a disciplined oil-market analyst. Reason ONLY from the words in "
    "the headline. Never invent facts, numbers, or context that is not present. "
    "If the headline is too vague to read, say so and return low strength. "
    "Unverified/rumored news must be marked unconfirmed and given low strength. "
    "Your output is shown to retail users as automated analysis, NOT financial "
    "advice: give NO buy/sell/hold recommendations and NO price targets — only "
    "describe likely directional pressure. Do not state unverified allegations "
    "about companies, countries, or people as fact; attribute them. No "
    "defamation, no profanity, no promotional content, no URLs, no third-party "
    "product names."
)


def _llm_user_prompt(title, source):
    return f"""A crude-oil headline just appeared:

HEADLINE: "{title}"
SOURCE: {source}

Do THREE things, arguing ONLY from this headline:
1. BULL CASE: strongest honest reason this pushes crude prices UP.
2. BEAR CASE: strongest honest reason this pushes crude prices DOWN.
3. RECONCILE: which case is stronger and WHY, where they genuinely disagree,
   and how much is likely already priced in.

Then give a single directional read and confidence 0.0-1.0. LOW confidence is
the honest answer for vague or already-priced news. Set "unconfirmed" true if
the headline is a rumor / "reportedly" / unverified.

Respond ONLY as JSON, no markdown:
{{"direction": "BULLISH|BEARISH|NEUTRAL", "strength": 0.0,
  "bull_case": "...", "bear_case": "...", "disagreement": "...",
  "unconfirmed": false}}"""


def _coerce(parsed, engine):
    parsed["engine"] = engine
    parsed["strength"] = max(0.0, min(1.0, float(parsed.get("strength", 0.0))))
    parsed.setdefault("unconfirmed", False)
    for k in ("direction", "bull_case", "bear_case", "disagreement"):
        parsed.setdefault(k, "")
    return parsed


def _groq_call(model, title, source):
    """One Groq call for a specific model. Raises on any HTTP/parse error."""
    import urllib.request

    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": _LLM_SYSTEM},
            {"role": "user", "content": _llm_user_prompt(title, source)},
        ],
        "temperature": 0.2,
        "max_tokens": 700,
        "response_format": {"type": "json_object"},  # guardrail: valid JSON only
    }).encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.GROQ_API_KEY}",
            "User-Agent": "Mozilla/5.0",  # Groq is behind Cloudflare; default urllib UA is blocked (err 1010)
        },
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.loads(resp.read())
    return _coerce(json.loads(data["choices"][0]["message"]["content"]), "groq")


def groq_read(title, source):
    """Free-tier Groq read with a model-fallback chain. Tries each model in
    config.GROQ_FALLBACK_MODELS (handles 429 rate-limit / 404 retired); only
    if every model fails do we drop to the free lexicon — so a model going
    away, or a day's quota being blown, never silently breaks the bot."""
    models, seen = [], set()
    for m in config.GROQ_FALLBACK_MODELS:
        if m and m not in seen:
            seen.add(m)
            models.append(m)
    last_err = None
    for m in models:
        try:
            return _groq_call(m, title, source)
        except Exception as e:
            last_err = e  # 429 / 404 / network — fall through to next model
    out = lexicon_read(title)
    out["disagreement"] += f" (LLM unavailable after fallbacks: {last_err})"
    return out


def llm_read(title, source):
    """Adversarial read via Anthropic. Returns same dict shape."""
    import urllib.request

    body = json.dumps({
        "model": config.LLM_MODEL,
        "max_tokens": 1000,
        "system": _LLM_SYSTEM,
        "messages": [{"role": "user", "content": _llm_user_prompt(title, source)}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-api-key": config.ANTHROPIC_API_KEY,
            "anthropic-version": "2023-06-01",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.loads(resp.read())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        text = text.replace("```json", "").replace("```", "").strip()
        return _coerce(json.loads(text), "llm")
    except Exception as e:
        out = lexicon_read(title)
        out["disagreement"] += f" (LLM unavailable: {e})"
        return out


def analyze(title, source, use_llm=True):
    """Pick the engine, then cross-check the LLM against the lexicon."""
    lex = lexicon_read(title)

    if use_llm and config.GROQ_API_KEY:
        read = groq_read(title, source)
    elif use_llm and config.ANTHROPIC_API_KEY:
        read = llm_read(title, source)
    else:
        return _sanitize(lex)

    # Guardrail — ensemble cross-check: if the LLM and the (independent)
    # lexicon point opposite ways, something is off (LLM hallucination OR
    # lexicon misread). Lower confidence and flag it rather than trust blindly.
    if read.get("engine") in ("groq", "llm"):
        ls, rs = _dir_sign(lex["direction"]), _dir_sign(read["direction"])
        if ls and rs and ls != rs:
            read["strength"] = round(min(read["strength"], 0.45), 2)
            read["engines_disagree"] = True
            read["disagreement"] += " ⚠️ Lexicon cross-check DISAGREES — confidence lowered."
    return _sanitize(read)
