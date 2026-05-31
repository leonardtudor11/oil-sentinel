"""
Telegram command handler — runs in its own thread, long-polling getUpdates.

Handles /start /stop /privacy /help (and /stats for the owner). Security:
  - NEVER echoes user input into any broadcast — replies are fixed templates,
    so no user (or other bot) can inject content others receive.
  - Per-user flood throttle (drops bursts) so nobody can spam us into Telegram
    rate-limits or wasted work.
  - Ignores other bots, non-private chats, and non-text messages.
  - Self-healing loop: any error sleeps and retries; it can't crash the watcher.
"""

import os
import html
import time
import json
import datetime as dt
import threading
import urllib.parse
import urllib.request

import config
import subscribers
import analysis

_DIR = os.path.dirname(__file__)
_OFFSET_PATH = os.path.join(_DIR, "commands_offset.json")
_STATE_PATH = os.path.join(_DIR, "state.json")     # news thread owns it; we read cached vol
_RECENT_PATH = os.path.join(_DIR, "recent.json")   # last alerts for /latest
_recent = {}                 # chat_id -> [recent command timestamps]
_recent_lock = threading.Lock()

_DISCLAIMER = "⚠️ Automated analysis, NOT financial advice. Always DYOR."

WELCOME = (
    "🛢 <b>Oil Sentinel</b> — free crude-oil news signals.\n\n"
    "I watch oil news 24/7 and send a bull-vs-bear read on what may move crude, "
    "with a confidence score and source.\n\n"
    "✅ You're <b>subscribed</b>.\n"
    "/stop — unsubscribe &amp; delete your data anytime\n"
    "/privacy — how your data is handled\n"
    "/help — commands\n\n"
    "⚠️ <b>NOT financial advice.</b> Headlines can be wrong or already priced in. "
    "Do your own research (DYOR). You act at your own risk."
)

GROUP_WELCOME = (
    "🛢 <b>Oil Sentinel</b> is now active in this group.\n\n"
    "I'll post bull-vs-bear reads on oil-moving news here. Anyone can use "
    "/latest /vol /next /status. A group admin can /stop to remove me.\n\n"
    "⚠️ <b>NOT financial advice.</b> Automated analysis — headlines can be wrong "
    "or already priced in. Everyone here should DYOR."
)

# In groups, these commands change the subscription — admins only.
_GROUP_ADMIN_CMDS = {"/start", "/stop", "/unsubscribe", "/mute", "/unmute"}

HELP = (
    "<b>Oil Sentinel — commands</b>\n"
    "/start — subscribe · /stop — unsubscribe + erase\n"
    "/latest — recent signals\n"
    "/price — live WTI price · /chart — live chart\n"
    "/vol — volatility regime\n"
    "/positioning — weekly COT longs vs shorts\n"
    "/next — upcoming EIA/API/rig reports\n"
    "/sources — what I watch · /status — health\n"
    "/mute · /unmute — pause/resume alerts\n"
    "/privacy · /about · /help\n\n" + _DISCLAIMER
)


def _privacy_text():
    return (
        "<b>Privacy &amp; your data</b>\n"
        f"Controller: Mirel Leonard Tudor ({config.CONTACT_EMAIL}).\n\n"
        "<b>Stored:</b> only your Telegram chat ID + subscribe date. No names, "
        "no message content, nothing else.\n"
        "<b>Purpose:</b> to send the oil-news alerts you opted into.\n"
        "<b>Lawful basis:</b> your consent (you pressed /start).\n"
        "<b>Sharing:</b> never sold or shared. Headlines are analysed by a "
        "third-party LLM, but your personal data is never sent to it.\n"
        "<b>Retention:</b> until you /stop — then deleted immediately.\n"
        "<b>Your rights (GDPR):</b> access, erasure (/stop), withdraw consent "
        "anytime.\n\n" + _DISCLAIMER
    )


def _about_text():
    return ("🛢 <b>Oil Sentinel</b>\n" + html.escape(config.ABOUT_BLURB) + "\n\n"
            "I watch oil news 24/7 and send a bull-vs-bear read (free LLM + lexicon "
            "cross-check) when something notable fires.\n\n" + _DISCLAIMER)


def _cached_vol():
    """Read the volatility regime the news thread cached — no network call here."""
    try:
        with open(_STATE_PATH) as f:
            v = json.load(f).get("vol")
        if v:
            return v.get("regime", "unknown"), v.get("note", "")
    except Exception:
        pass
    return "unknown", "no reading yet"


def _recent_list():
    try:
        with open(_RECENT_PATH) as f:
            return json.load(f)
    except Exception:
        return []


def _next_events():
    """Next occurrence of each scheduled report, soonest first."""
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for ev in config.SCHEDULED_EVENTS:
        days = (ev["weekday"] - now.weekday()) % 7
        t = (now + dt.timedelta(days=days)).replace(
            hour=ev["utc_hour"], minute=ev["utc_min"], second=0, microsecond=0)
        if t < now:
            t += dt.timedelta(days=7)
        hrs = int((t - now).total_seconds() // 3600)
        out.append((t, f"{ev['name']}: in ~{hrs}h ({t.strftime('%a %H:%M')} UTC)"))
    out.sort()
    return [line for _, line in out]


def _cached_spot():
    try:
        with open(_STATE_PATH) as f:
            s = json.load(f).get("spot")
        if s and s.get("price") is not None:
            return s.get("price"), s.get("chg")
    except Exception:
        pass
    return None, None


def _cached_cot():
    try:
        with open(_STATE_PATH) as f:
            c = json.load(f).get("cot")
        if c:
            return c.get("data")
    except Exception:
        pass
    return None


def _load_offset():
    try:
        with open(_OFFSET_PATH) as f:
            return json.load(f).get("offset", 0)
    except (FileNotFoundError, ValueError):
        return 0


def _save_offset(offset):
    tmp = _OFFSET_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"offset": offset}, f)
    os.replace(tmp, _OFFSET_PATH)


def _send(chat_id, text):
    if not config.TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=payload), timeout=20)
    except Exception:
        pass  # one failed reply must never crash the loop


def _flood_ok(chat_id, now_ts):
    """True if this chat is under the command-rate limit; else drop silently."""
    with _recent_lock:
        arr = [t for t in _recent.get(chat_id, []) if now_ts - t < config.CMD_WINDOW_SEC]
        arr.append(now_ts)
        _recent[chat_id] = arr
        if len(_recent) > 10000:           # bound memory against id-spray abuse
            _recent.clear()
        return len(arr) <= config.CMD_MAX_PER_WINDOW


def _is_group_admin(chat_id, user_id):
    """True only if user_id is creator/admin of the group — gates group subs."""
    if user_id is None:
        return False
    try:
        url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getChatMember"
        params = urllib.parse.urlencode({"chat_id": chat_id, "user_id": user_id})
        with urllib.request.urlopen(url + "?" + params, timeout=15) as resp:
            status = json.loads(resp.read()).get("result", {}).get("status")
        return status in ("creator", "administrator")
    except Exception:
        return False


def _handle(update):
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    frm = msg.get("from", {})
    chat = msg.get("chat", {})
    if frm.get("is_bot"):                   # ignore other bots
        return
    ctype = chat.get("type")
    if ctype not in ("private", "group", "supergroup"):
        return
    chat_id = chat.get("id")
    if chat_id is None:
        return
    if not _flood_ok(chat_id, time.time()):  # anti-flood: drop, no reply
        return

    text = (msg.get("text") or "").strip()
    if not text:
        return
    cmd = text.split()[0].split("@")[0].lower()  # strip @BotName used in groups
    is_group = ctype in ("group", "supergroup")
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

    # In groups, only an admin may change the group's subscription.
    if is_group and cmd in _GROUP_ADMIN_CMDS and not _is_group_admin(chat_id, frm.get("id")):
        _send(chat_id, "Only a group admin can change this group's Oil Sentinel subscription.")
        return

    if cmd == "/start":
        res = subscribers.add(chat_id, now_iso)
        if res == "full":
            _send(chat_id, "⏳ At capacity right now — try again later.")
        else:
            _send(chat_id, GROUP_WELCOME if is_group else WELCOME)
    elif cmd in ("/stop", "/unsubscribe"):
        subscribers.remove(chat_id)
        _send(chat_id, "✅ Unsubscribed. Your data has been deleted. /start to rejoin.")
    elif cmd == "/privacy":
        _send(chat_id, _privacy_text())
    elif cmd == "/about":
        _send(chat_id, _about_text())
    elif cmd == "/vol":
        regime, note = _cached_vol()
        _send(chat_id, f"📈 <b>Volatility regime:</b> {regime}\n{html.escape(note)}\n\n{_DISCLAIMER}")
    elif cmd == "/next":
        evs = _next_events()
        body = "\n".join("• " + e for e in evs) if evs else "Nothing scheduled."
        _send(chat_id, f"📅 <b>Upcoming reports</b>\n{body}\n\n{_DISCLAIMER}")
    elif cmd == "/sources":
        _send(chat_id, f"📰 Watching <b>{len(config.NEWS_FEEDS)} feeds</b>: OilPrice, "
              "Rigzone, MarketWatch, Investing.com commodities, and Google News queries "
              "(OPEC, WTI/Brent, Iran/Hormuz, Russia, OPEC+, Venezuela/Libya/Nigeria, "
              f"Red Sea/Houthi).\n\n{_DISCLAIMER}")
    elif cmd == "/status":
        regime, _ = _cached_vol()
        evs = _next_events()
        nxt = evs[0] if evs else "no report scheduled"
        _send(chat_id, f"🟢 <b>Oil Sentinel — running</b>\nFeeds watched: "
              f"{len(config.NEWS_FEEDS)}\nVolatility regime: {regime}\nNext: {nxt}\n\n{_DISCLAIMER}")
    elif cmd == "/latest":
        recent = _recent_list()
        if not recent:
            _send(chat_id, f"No alerts yet — you'll get them as oil news breaks.\n\n{_DISCLAIMER}")
        else:
            lines = [f"• <b>{html.escape(str(r.get('dir','')))}</b> "
                     f"({float(r.get('conf', 0)):.2f}) — {html.escape(str(r.get('t','')))}"
                     for r in recent[:3]]
            _send(chat_id, "🕑 <b>Recent signals</b>\n" + "\n".join(lines) + f"\n\n{_DISCLAIMER}")
    elif cmd == "/mute":
        ok = subscribers.set_muted(chat_id, True)
        _send(chat_id, "🔇 Alerts paused — /unmute to resume. (Still subscribed.)"
              if ok else "You're not subscribed yet — /start first.")
    elif cmd == "/unmute":
        ok = subscribers.set_muted(chat_id, False)
        _send(chat_id, "🔔 Alerts resumed." if ok else "You're not subscribed yet — /start first.")
    elif cmd == "/price":
        p, chg = _cached_spot()
        if p is None:
            _send(chat_id, f"Price unavailable right now — try shortly.\n\n{_DISCLAIMER}")
        else:
            ar = "▲" if (chg or 0) >= 0 else "▼"
            _send(chat_id, f"💵 <b>WTI crude</b> ${p:.2f}  {ar}{abs(chg or 0):.1f}% vs prev close\n"
                  f"📊 Live chart: {config.CHART_URL}\n\n{_DISCLAIMER}")
    elif cmd == "/chart":
        _send(chat_id, f"📊 <b>Live WTI chart</b>\n{config.CHART_URL}\n\n{_DISCLAIMER}")
    elif cmd == "/positioning":
        c = _cached_cot()
        if not c:
            _send(chat_id, f"Positioning data unavailable right now — try later.\n\n{_DISCLAIMER}")
        else:
            side = "net LONG" if c["net"] >= 0 else "net SHORT"
            _send(chat_id,
                  f"🧭 <b>CFTC COT — WTI speculators</b>\n"
                  f"{side}: {c['net']:,} contracts\n"
                  f"Long {c['long']:,} · Short {c['short']:,}  ({c['long_pct']}% long)\n"
                  f"Week change: long {c['dL']:+,} · short {c['dS']:+,}\n"
                  f"As of {c['date']}\n\n"
                  f"⚠️ <b>Rough reference only.</b> Weekly &amp; lagged — Tuesday positions "
                  f"released Friday. NOT live, NOT precise, NOT financial advice. DYOR.")
    elif cmd == "/stats" and str(chat_id) == str(config.TELEGRAM_CHAT_ID):
        _send(chat_id, f"📊 Subscribers: {subscribers.count()}")
    else:
        _send(chat_id, HELP)


def poll_loop():
    """Long-poll getUpdates forever. Self-healing — never raises out."""
    offset = _load_offset()
    while True:
        try:
            url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getUpdates"
            params = urllib.parse.urlencode({
                "offset": offset,
                "timeout": 25,
                "allowed_updates": json.dumps(["message"]),
            })
            req = urllib.request.Request(url + "?" + params)
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read())
            for up in data.get("result", []):
                offset = up["update_id"] + 1
                try:
                    _handle(up)
                except Exception:
                    pass
            _save_offset(offset)
        except Exception:
            time.sleep(5)  # network hiccup / transient error — back off and retry


def start():
    if not config.TELEGRAM_BOT_TOKEN:
        print("[commands] no bot token — command listener disabled.")
        return
    t = threading.Thread(target=poll_loop, name="bot-commands", daemon=True)
    t.start()
    print("[commands] listening for /start /stop /privacy /help.")
