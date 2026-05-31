"""
Oil News Sentinel — configuration.

Everything you'll want to tune lives here. No trading, no execution:
this tool WATCHES oil-market news and volatility 24/7 and WAKES YOU via
Telegram with a cited, confidence-scored read. You make every decision.
"""

import os


def _load_dotenv():
    """Load secrets from a local .env file (KEY=VALUE per line) if present.

    Keeps secrets out of this file and out of git. On the server, systemd
    injects the same env vars instead, so this is a no-op there. Tiny on
    purpose — no extra dependency needed.
    """
    path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()

# ---------------------------------------------------------------------------
# TELEGRAM ALERTING
# ---------------------------------------------------------------------------
# 1. Open Telegram, search for "@BotFather", send /newbot, follow prompts.
# 2. It gives you a token -> put it in TELEGRAM_BOT_TOKEN (or set env var).
# 3. Message your new bot once, then visit:
#    https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates
#    and read the "chat":{"id": ...} value -> put it in TELEGRAM_CHAT_ID.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ---------------------------------------------------------------------------
# LLM FOR ADVERSARIAL ANALYSIS (optional but recommended)
# ---------------------------------------------------------------------------
# If set, the bull/bear/reconciler agents use a real LLM. If left blank,
# the tool falls back to a transparent lexicon-based sentiment read so it
# still runs with zero external dependencies/cost.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
LLM_MODEL = "claude-sonnet-4-20250514"

# ---------------------------------------------------------------------------
# GROQ — free-tier LLM brain (no credit card). Preferred when set.
# ---------------------------------------------------------------------------
# Get a free key at console.groq.com -> API Keys (no card needed).
# If set, the bull/bear read uses Groq's Llama; the lexicon still runs
# alongside as a cross-check, and is the fallback if Groq errors or the
# daily cap is hit. Provider order: Groq -> Anthropic -> lexicon.
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
# Fallback chain: if the primary model is rate-limited (429) or retired (404),
# try the next one; only if ALL fail do we drop to the free lexicon. A model
# going away — or one day's quota being blown — never silently breaks the bot.
GROQ_FALLBACK_MODELS = [
    GROQ_MODEL,
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",  # smallest -> highest free limit, last resort
]
# Stop calling the LLM after this many calls/day (protects the free quota).
# Remaining headlines that day use the free lexicon — nobody is cut off.
LLM_DAILY_CAP = 500

# ---------------------------------------------------------------------------
# MULTI-USER (Telegram subscription) + abuse guards
# ---------------------------------------------------------------------------
SUBSCRIBER_MAX = 2000        # safety cap on broadcast size / abuse
CMD_MAX_PER_WINDOW = 5       # per-user command flood guard
CMD_WINDOW_SEC = 15
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "you@example.com")  # set in .env; GDPR contact
# Max chars per LLM-generated field shown to users (anti-abuse / tidy alerts).
LLM_FIELD_MAXLEN = 500
# Shown by /about — edit freely (e.g. add a link to your other free tools).
ABOUT_BLURB = ("Built by Mirel Leonard Tudor — independent maker of free tools. "
               "Feedback welcome.")
# Live WTI chart (TradingView front-month) — opens a real-time interactive chart.
CHART_URL = "https://www.tradingview.com/symbols/NYMEX-CL1!/"

# ---------------------------------------------------------------------------
# DATA SOURCES  (all free / public RSS — no API keys needed)
# ---------------------------------------------------------------------------
# These are public RSS feeds. Add/remove freely. The tool de-duplicates
# headlines across feeds.
NEWS_FEEDS = [
    # Oil & energy focused
    "https://oilprice.com/rss/main",
    "https://www.rigzone.com/news/rss/rigzone_latest.aspx",
    # Broad market / macro (oil-sensitive)
    "https://feeds.marketwatch.com/marketwatch/marketpulse/",
    "https://www.investing.com/rss/news_11.rss",   # commodities
    # Reuters/AP-style aggregators via Google News queries (free)
    "https://news.google.com/rss/search?q=crude+oil+OPEC&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=WTI+brent+oil+price&hl=en-US&gl=US&ceid=US:en",
    # Geopolitics / supply-shock queries (the surprises that move oil)
    "https://news.google.com/rss/search?q=Iran+oil+sanctions+OR+Strait+of+Hormuz&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=Russia+oil+export+sanctions+crude&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=OPEC%2B+decision+OR+production+cut+OR+quota&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=Venezuela+OR+Libya+OR+Nigeria+oil+production&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=Red+Sea+OR+Houthi+tanker+oil&hl=en-US&gl=US&ceid=US:en",
]

# Keywords that mark a headline as oil-relevant (cheap pre-filter before analysis)
OIL_KEYWORDS = [
    "oil", "crude", "wti", "brent", "opec", "opec+", "barrel", "petroleum",
    "refinery", "refining", "shale", "drilling", "rig", "eia", "inventory",
    "inventories", "gasoline", "distillate", "distillates", "energy", "saudi",
    "russia oil", "pipeline", "strait of hormuz", "sanctions oil",
    # supply / geopolitics / products
    "tanker", "diesel", "jet fuel", "spr", "strategic petroleum reserve",
    "embargo", "export ban", "force majeure", "houthi", "red sea",
    "iran oil", "venezuela oil", "libya oil", "nigeria oil", "urals", "keystone",
]

# ---------------------------------------------------------------------------
# SOURCE TRUST  (guardrail: flag low-trust sources, mark high-trust ones)
# ---------------------------------------------------------------------------
# Substrings matched against the feed name AND the headline (Google News
# embeds the outlet in the title, e.g. "... - Reuters").
HIGH_TRUST_SOURCES = [
    "reuters", "bloomberg", "financial times", "wall street journal", "cnbc",
    "associated press", "ap news", "eia", "opec", "platts", "argus",
    "s&p global", "energy information administration", "the economist",
]
# Headlines older than this (hours) get a "stale — likely priced in" flag.
STALE_HOURS = 6

# ---------------------------------------------------------------------------
# SCHEDULED EVENTS  (the *predictable* structure of when oil moves)
# ---------------------------------------------------------------------------
# These recur weekly/periodically. The tool counts down to them and tags
# any news landing near them as "scheduled" (i.e. you are likely already
# late to the move) vs "surprise".
# Times are UTC. EIA petroleum status report: Wednesdays ~15:30 UTC.
# API (American Petroleum Institute): Tuesdays ~20:30 UTC.
SCHEDULED_EVENTS = [
    {"name": "EIA Weekly Petroleum Status Report", "weekday": 2, "utc_hour": 15, "utc_min": 30},
    {"name": "API Weekly Crude Stock", "weekday": 1, "utc_hour": 20, "utc_min": 30},
    {"name": "Baker Hughes Rig Count", "weekday": 4, "utc_hour": 17, "utc_min": 0},
]
# OPEC meetings are irregular — the tool flags any headline containing
# "opec" + "meeting"/"decision"/"cut"/"quota" as a high-importance event.

# ---------------------------------------------------------------------------
# VOLATILITY REGIME
# ---------------------------------------------------------------------------
# Pulled free from a public source. Used to tell you how much to trust ANY
# read right now. High volatility = lower trust in any single signal.
VOL_LOOKBACK_DAYS = 20
VOL_HIGH_THRESHOLD = 0.035   # ~3.5% daily stdev = "chaotic" regime
VOL_LOW_THRESHOLD = 0.015    # below this = "calm" regime

# ---------------------------------------------------------------------------
# ALERT SENSITIVITY  (start broad — "everything notable" — tune down later)
# ---------------------------------------------------------------------------
# Minimum absolute sentiment score (0-1) to bother alerting. Lower = more alerts.
ALERT_MIN_STRENGTH = 0.4     # 0.0=everything · 0.4=clear-driver only (balanced) · 0.7=high-confidence only
# Always alert on scheduled events and OPEC headlines regardless of strength.
ALWAYS_ALERT_ON_EVENTS = True
# Don't re-alert the same headline within this many minutes.
DEDUP_WINDOW_MIN = 180
# How often the watcher polls the feeds (seconds).
POLL_INTERVAL_SEC = 300
