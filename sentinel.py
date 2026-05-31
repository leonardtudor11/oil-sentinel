"""
Oil News Sentinel — main watcher.

Runs 24/7. Polls free oil-news feeds, analyses each new headline with an
adversarial bull/bear/reconciler read (Groq free LLM with a lexicon
cross-check, or lexicon-only), checks the volatility regime and the
scheduled-event calendar, and BROADCASTS a Telegram alert to all subscribers
when something notable fires. It NEVER trades. Users make every call.

A second thread (bot_commands) handles /start /stop /privacy so people can
subscribe. Run:  python sentinel.py   ·   Test:  python sentinel.py --once
"""

import sys
import os
import json
import time
import html
import datetime as dt
import urllib.parse
import urllib.request
import urllib.error

import config
import data_layer
import analysis
import subscribers
import bot_commands

# Persistent state: dedup memory + cached daily volatility + daily LLM count.
# Survives restarts so we never re-spam old headlines after a crash or reboot.
STATE_PATH = os.path.join(os.path.dirname(__file__), "state.json")
RECENT_PATH = os.path.join(os.path.dirname(__file__), "recent.json")  # last alerts for /latest


def load_state():
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        # No (or corrupt) state file == first run. Seed without alerting.
        return {"seen": {}, "vol": None, "fresh": True}


def save_state(state):
    state["fresh"] = False
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)  # atomic — never leaves a half-written file


def prune_seen(seen, now):
    """Drop dedup entries older than the dedup window so state.json stays small."""
    cutoff = now - dt.timedelta(minutes=config.DEDUP_WINDOW_MIN)
    out = {}
    for k, v in seen.items():
        try:
            if dt.datetime.fromisoformat(v) > cutoff:
                out[k] = v
        except ValueError:
            continue
    return out


def get_vol_cached(state, now):
    """Volatility regime is daily data — fetch at most once per day, then cache."""
    today = now.date().isoformat()
    cached = state.get("vol")
    if cached and cached.get("date") == today:
        return (cached["regime"], cached["std"], cached["note"])
    regime, std, note = data_layer.get_volatility_regime()
    if regime != "unknown":  # don't cache a failed fetch — retry next pass
        state["vol"] = {"date": today, "regime": regime, "std": std, "note": note}
    return (regime, std, note)


def get_cot_cached(state, now):
    """CFTC COT is weekly — fetch at most once/day, then cache (keep last good)."""
    today = now.date().isoformat()
    c = state.get("cot")
    if c and c.get("fetched") == today:
        return c.get("data")
    data = data_layer.get_cot_positioning()
    if data:
        state["cot"] = {"fetched": today, "data": data}
        return data
    return c.get("data") if c else None


def send_telegram(chat_id, text):
    """Send to ONE chat. Returns False only if the user blocked/deleted the bot
    (HTTP 403) so the caller can prune them; True otherwise."""
    if not config.TELEGRAM_BOT_TOKEN:
        print(f"[telegram not configured — would send to {chat_id}]\n{text}\n")
        return True
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=payload), timeout=20)
        return True
    except urllib.error.HTTPError as e:
        if e.code == 403:        # bot blocked or chat deactivated -> prune
            return False
        print(f"[telegram send failed {e.code} for {chat_id}]")
        return True
    except Exception as e:
        print(f"[telegram send error for {chat_id}: {e}]")
        return True


def broadcast(text):
    """Send an alert to every (non-muted) subscriber; prune anyone who blocked
    the bot. Light throttle keeps us well under Telegram's 30 msg/sec limit."""
    dead = []
    for cid in subscribers.active_chat_ids():
        if not send_telegram(cid, text):
            dead.append(cid)
        time.sleep(0.05)
    for cid in dead:
        subscribers.remove(cid)
    return len(dead)


def record_recent(item, read, now):
    """Keep the last few alerts on disk so /latest can show them (best-effort)."""
    rec = {"t": item["title"][:120], "dir": read.get("direction", ""),
           "conf": read.get("strength", 0.0), "ts": now.isoformat()}
    try:
        try:
            with open(RECENT_PATH) as f:
                lst = json.load(f)
        except (FileNotFoundError, ValueError):
            lst = []
        lst.insert(0, rec)
        tmp = RECENT_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(lst[:5], f)
        os.replace(tmp, RECENT_PATH)
    except Exception:
        pass


def _age_text(published, now):
    mins = (now - published).total_seconds() / 60
    if mins < 1:
        return "just now", False
    if mins < 90:
        return f"{int(mins)}m ago", mins > config.STALE_HOURS * 60
    return f"{int(mins / 60)}h ago", mins > config.STALE_HOURS * 60


def _conf_bar(conf):
    filled = max(0, min(5, round(conf * 5)))
    return "▰" * filled + "▱" * (5 - filled)


def _arrow(direction):
    d = str(direction).upper()
    if "BULL" in d:
        return "📈"
    if "BEAR" in d:
        return "📉"
    return "➡️"


def format_alert(item, read, sched_notes, vol, corro_count, tier, spot, cot, now):
    regime, std, vol_note = vol
    std_txt = f"{std*100:.1f}%/day" if std else "n/a"
    age_txt, stale = _age_text(item["published"], now)

    # Escape every dynamic field — a headline with & < > would otherwise
    # break Telegram's HTML parser and the whole message silently fails.
    title = html.escape(item["title"])
    source = html.escape(item["source"])
    link = html.escape(item["link"])
    chart = html.escape(config.CHART_URL)
    direction = html.escape(str(read["direction"]))
    bull = html.escape(str(read["bull_case"]))
    bear = html.escape(str(read["bear_case"]))
    recon = html.escape(str(read["disagreement"]))

    flags = []
    if analysis.is_opec_event(item["title"]):
        flags.append("🛢 OPEC EVENT")
    if sched_notes:
        flags.append("📅 " + html.escape("; ".join(sched_notes)))
    if corro_count <= 1:
        flags.append("⚠️ single source — unconfirmed")
    if read.get("unconfirmed"):
        flags.append("⚠️ unverified / rumor")
    if read.get("engines_disagree"):
        flags.append("⚠️ engines disagree")
    if stale:
        flags.append("⏳ stale — may be priced in")
    flag_line = ("\n" + " · ".join(flags)) if flags else ""

    conf = read["strength"]
    conf_label = "HIGH" if conf >= 0.7 else "MODERATE" if conf >= 0.4 else "LOW"
    trust = "HIGH" if tier == "high" else "std"

    price_line = ""
    if spot and spot[0] is not None:
        p, chg = spot
        ar = "▲" if (chg or 0) >= 0 else "▼"
        price_line = f"\n💵 WTI ${p:.2f} {ar}{abs(chg or 0):.1f}% vs prev · regime {regime} ({std_txt})"

    cot_line = ""
    if cot:
        side = "net LONG" if cot["net"] >= 0 else "net SHORT"
        cot_line = (f"\n🧭 COT specs: {side} {abs(cot['net'])//1000}k "
                    f"({cot['long']//1000}k L / {cot['short']//1000}k S) — "
                    f"weekly · lagged · rough ref, as of {cot['date']}")

    return (
        f"{_arrow(direction)} <b>{direction}</b>  ·  {_conf_bar(conf)} {conf:.2f} ({conf_label})\n"
        f"🛢 <b>{title}</b>\n"
        f"<i>{source}</i> · 📰 {corro_count} src · 🛡 {trust} · {age_txt}{flag_line}"
        f"{price_line}{cot_line}\n\n"
        f"<blockquote expandable>🟢 <b>Bull:</b> {bull}\n"
        f"🔴 <b>Bear:</b> {bear}\n"
        f"⚖️ <b>Reconcile:</b> {recon}</blockquote>\n"
        f"📊 <a href='{chart}'>Live chart</a>  ·  🔗 <a href='{link}'>source</a>  ·  ({read['engine']})\n"
        f"⚠️ <b>NOT financial advice</b> · DYOR · /stop"
    )


def run_pass(verbose=True):
    now = dt.datetime.now(dt.timezone.utc)
    state = load_state()
    first_run = bool(state.get("fresh"))

    vol = get_vol_cached(state, now)
    cot = get_cot_cached(state, now)
    spot = data_layer.get_spot()
    state["spot"] = {"price": spot[0], "chg": spot[1]}
    sched_notes = analysis.tag_schedule(now)
    items = data_layer.filter_oil_news(data_layer.fetch_headlines())
    items.sort(key=lambda x: x["published"], reverse=True)
    corro = data_layer.build_corroboration(items)  # anti-fake-news guardrail

    # Daily LLM-call cap: protect the free quota. Past the cap, fall back to
    # the lexicon for the rest of the day — nobody is cut off from news.
    today = now.date().isoformat()
    llm = state.get("llm") or {}
    if llm.get("date") != today:
        llm = {"date": today, "count": 0}

    seen = state.setdefault("seen", {})
    alerts_sent = 0
    new_count = 0
    for item in items[:25]:
        key = item["title"].lower()[:80]
        if key in seen:
            continue  # already handled — skip BEFORE the costly analysis step
        new_count += 1
        seen[key] = now.isoformat()
        if first_run:
            continue  # seed only — never flood on the very first run

        allow_llm = llm["count"] < config.LLM_DAILY_CAP
        read = analysis.analyze(item["title"], item["source"], use_llm=allow_llm)
        if read.get("engine") in ("groq", "llm"):
            llm["count"] += 1

        is_event = analysis.is_opec_event(item["title"]) or (
            bool(sched_notes) and analysis.is_scheduled_headline(item["title"])
        )
        if (config.ALWAYS_ALERT_ON_EVENTS and is_event) or read["strength"] >= config.ALERT_MIN_STRENGTH:
            tier = analysis.source_tier(item["source"], item["title"])
            broadcast(format_alert(item, read, sched_notes, vol,
                                   corro.get(key, 1), tier, spot, cot, now))
            record_recent(item, read, now)
            alerts_sent += 1

    state["seen"] = prune_seen(seen, now)
    state["llm"] = llm

    # Daily heartbeat / first-run summary — OWNER ONLY (operational, not a
    # signal). Subscribers only ever get real alerts, never this chatter.
    if state.get("last_heartbeat") != today:
        state["last_heartbeat"] = today
        if first_run:
            send_telegram(config.TELEGRAM_CHAT_ID,
                          f"🛢 <b>Oil Sentinel is live.</b> Watching {new_count} current "
                          f"headlines — only NEW ones alert from here. Vol regime: {vol[0]}.")
        else:
            send_telegram(config.TELEGRAM_CHAT_ID,
                          f"✅ <b>Daily check — alive.</b> Vol regime: {vol[0]}. "
                          f"Subscribers: {subscribers.count()}. "
                          f"Scan: {new_count} new of {len(items)}.")

    save_state(state)

    if verbose:
        ts = now.astimezone().strftime("%H:%M:%S")
        print(f"[{ts}] scanned {len(items)} headlines, {new_count} new, "
              f"sent {alerts_sent} alert(s) to {subscribers.count()} subs. "
              f"LLM calls today: {llm['count']}. Vol: {vol[0]}.")
    return alerts_sent


def main():
    once = "--once" in sys.argv
    print("Oil News Sentinel starting. Analysis-only, no trading. Ctrl+C to stop.")
    engine = "Groq LLM" if config.GROQ_API_KEY else ("Anthropic LLM" if config.ANTHROPIC_API_KEY else "lexicon (free)")
    print(f"[engine] {engine} + lexicon cross-check.")

    # Seed the owner so alerts always have at least one recipient.
    subscribers.ensure(config.TELEGRAM_CHAT_ID, dt.datetime.now(dt.timezone.utc).isoformat())

    if once:
        run_pass()
        return

    bot_commands.start()  # background thread: /start /stop /privacy /help
    while True:
        try:
            run_pass()
            time.sleep(config.POLL_INTERVAL_SEC)
        except KeyboardInterrupt:
            print("\nStopped.")
            break
        except Exception as e:
            print(f"[loop error: {e}] retrying in 60s")
            time.sleep(60)


if __name__ == "__main__":
    main()
