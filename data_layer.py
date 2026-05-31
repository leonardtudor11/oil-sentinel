"""
Data layer: pulls oil-relevant news from free RSS feeds and computes a
simple volatility regime read. No API keys required.
"""

import re
import socket
import datetime as dt
import feedparser
import requests

import config

# feedparser fetches via urllib with no timeout by default — a single hung
# feed would freeze the whole watcher. This bounds every network read.
socket.setdefaulttimeout(20)


def fetch_headlines():
    """Return a list of dicts: {title, link, published, source}."""
    items = []
    for url in config.NEWS_FEEDS:
        try:
            feed = feedparser.parse(url)
            source = feed.feed.get("title", url)
            for entry in feed.entries[:30]:
                title = entry.get("title", "").strip()
                if not title:
                    continue
                published = entry.get("published_parsed") or entry.get("updated_parsed")
                ts = (
                    dt.datetime(*published[:6], tzinfo=dt.timezone.utc)
                    if published else dt.datetime.now(dt.timezone.utc)
                )
                items.append({
                    "title": title,
                    "link": entry.get("link", ""),
                    "published": ts,
                    "source": source,
                })
        except Exception as e:
            print(f"[warn] feed failed: {url} ({e})")
    return items


def is_oil_relevant(title):
    low = title.lower()
    return any(kw in low for kw in config.OIL_KEYWORDS)


def filter_oil_news(items):
    """Keep only oil-relevant, de-duplicated by title."""
    seen = set()
    out = []
    for it in items:
        if not is_oil_relevant(it["title"]):
            continue
        key = it["title"].lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


_WORD_RE = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "as",
         "at", "by", "is", "be", "with", "from", "amid", "over", "after",
         "says", "say", "said", "new", "oil", "crude", "price", "prices"}


def _sig_words(title):
    return {w for w in _WORD_RE.findall(title.lower()) if len(w) > 3 and w not in _STOP}


def get_spot():
    """Live WTI spot + change-vs-prev-close from Yahoo CL=F (free, no key).
    Returns (price, change_pct) or (None, None) on any failure."""
    try:
        url = "https://query1.finance.yahoo.com/v8/finance/chart/CL=F?interval=1d&range=7d"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
        price = meta.get("regularMarketPrice") or (closes[-1] if closes else None)
        prev = meta.get("previousClose") or (closes[-2] if len(closes) >= 2 else None)
        if price is None or not prev:
            return (None, None)
        return (round(float(price), 2), round(100 * (price - prev) / prev, 2))
    except Exception:
        return (None, None)


def get_cot_positioning():
    """Free CFTC COT (legacy futures-only) speculator long/short for NYMEX WTI
    Financial. WEEKLY and LAGGED (Tue data, released Fri) — a rough sentiment
    reference only, not live or precise. Returns dict or None."""
    try:
        url = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
        params = {
            "$where": "market_and_exchange_names='WTI FINANCIAL CRUDE OIL - NEW YORK MERCANTILE EXCHANGE'",
            "$order": "report_date_as_yyyy_mm_dd DESC",
            "$limit": 1,
        }
        r = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        row = r.json()[0]
        L = int(float(row["noncomm_positions_long_all"]))
        S = int(float(row["noncomm_positions_short_all"]))
        dL = int(float(row.get("change_in_noncomm_long_all") or 0))
        dS = int(float(row.get("change_in_noncomm_short_all") or 0))
        return {
            "long": L, "short": S, "net": L - S, "dL": dL, "dS": dS,
            "date": str(row["report_date_as_yyyy_mm_dd"])[:10],
            "long_pct": round(100 * L / (L + S), 1) if (L + S) else 0,
        }
    except Exception:
        return None


def build_corroboration(items):
    """Anti-fake-news guardrail: for each headline, count how many DISTINCT
    sources report a similar story. 1 source = unconfirmed; 3+ = corroborated.

    Cheap O(n^2) token-overlap clustering over the (~<=85) filtered headlines.
    Returns {title_key: distinct_source_count}.
    """
    rows = [(it, _sig_words(it["title"])) for it in items]
    counts = {}
    for it, ws in rows:
        key = it["title"].lower()[:80]
        sources = {it["source"]}
        if ws:
            for other, ows in rows:
                if other is it or not ows:
                    continue
                union = len(ws | ows)
                if union and len(ws & ows) / union >= 0.5:
                    sources.add(other["source"])
        counts[key] = len(sources)
    return counts


def get_volatility_regime():
    """
    Free volatility read for WTI crude using Yahoo Finance daily closes
    (symbol CL=F, no key needed). Returns (regime_str, daily_stdev, note).
    Falls back gracefully to ("unknown", None, ...) on any failure.
    """
    try:
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
               "CL=F?interval=1d&range=2mo")
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        data = r.json()
        closes = data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        closes = [c for c in closes if c is not None]
        closes = closes[-(config.VOL_LOOKBACK_DAYS + 1):]
        if len(closes) < 5:
            return ("unknown", None, "insufficient price data")
        rets = [(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))]
        mean = sum(rets) / len(rets)
        var = sum((x - mean) ** 2 for x in rets) / len(rets)
        std = var ** 0.5
        if std >= config.VOL_HIGH_THRESHOLD:
            regime = "CHAOTIC"
            note = "High volatility — trust ANY single signal LESS. Moves are erratic."
        elif std <= config.VOL_LOW_THRESHOLD:
            regime = "CALM"
            note = "Low volatility — signals more reliable, but moves are smaller."
        else:
            regime = "NORMAL"
            note = "Normal volatility."
        return (regime, std, note)
    except Exception as e:
        return ("unknown", None, f"volatility fetch failed: {e}")
