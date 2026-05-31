# Oil Sentinel

A small Telegram bot that watches crude-oil news around the clock and sends you a quick, plain-language read on each notable headline — is it likely good or bad for oil prices, how sure it is, and whether it's even worth your attention.

It **never trades and never tells you to buy or sell**. It just watches the news so you don't have to, and hands you the context. Every decision stays with you.

> ⚠️ **Not financial advice.** This is automated analysis of public news. Headlines can be wrong, late, or already priced in. Always do your own research.

---

## What it does

- Reads free public oil-news feeds 24/7.
- For each fresh headline, it argues the **bull case** and the **bear case**, then gives a **direction** and a **confidence** — and is happy to say *"no clear edge"* when that's the honest answer.
- Flags the things that should make you cautious:
  - **Single source** vs. **confirmed by several** (a guard against fake or premature news).
  - **Rumor / "reportedly"** language → marked *unverified*.
  - **Scheduled reports** (EIA, OPEC, etc.) where the market has often already moved.
  - **Stale** headlines that are probably priced in.
- Adds quick context: the **current WTI price**, the **market mood** (calm / normal / chaotic), and a **rough weekly snapshot** of how speculators are positioned.
- Sends it all as a clean Telegram message. De-duplicates so you're never spammed.

## Try it

Open **[@OilCfd_Bot](https://t.me/OilCfd_Bot)** on Telegram and tap **Start**.

You can also add it to a group (a group admin sends `/start`) so everyone there gets the alerts.

**Commands:**

| | |
|---|---|
| `/start` · `/stop` | subscribe · unsubscribe (and delete your data) |
| `/latest` | the last few signals |
| `/price` · `/chart` | live WTI price · live chart |
| `/vol` | current market mood |
| `/positioning` | weekly longs-vs-shorts snapshot |
| `/next` | countdown to the next big report |
| `/status` · `/sources` | what it's doing · what it watches |
| `/mute` · `/unmute` | pause / resume without leaving |
| `/privacy` · `/about` | your data · about |

## How it decides (in plain terms)

It reads only the headline — no crystal ball. A free AI model weighs both sides and scores its confidence, and a simple keyword check runs alongside as a second opinion. **If the two disagree, the confidence is lowered and the message says so.** Vague or rumored news gets low confidence on purpose. The goal is honesty, not noise.

## Run your own copy

1. **Create a Telegram bot:** message [@BotFather](https://t.me/BotFather), send `/newbot`, copy the token.
2. **(Optional) Get a free AI key** at [console.groq.com](https://console.groq.com) for smarter reads. Skip it and the bot still works for free using the keyword fallback.
3. **Add your keys** to a file named `.env` (copy `.env.example`):
   ```
   TELEGRAM_BOT_TOKEN=your-token
   TELEGRAM_CHAT_ID=your-chat-id
   GROQ_API_KEY=your-groq-key      # optional
   CONTACT_EMAIL=you@example.com   # shown in the privacy notice
   ```
4. **Install and run:**
   ```bash
   pip install -r requirements.txt
   python sentinel.py            # runs continuously
   python sentinel.py --once     # one pass, for testing
   ```

To keep it running 24/7 without your computer on, host it on any always-on machine (a small cloud server works well) and run it as a background service. Everything it needs is free.

## Your privacy

If you subscribe, the only thing stored is your Telegram chat ID and the date you joined — no names, no message content. `/stop` deletes it immediately. The bot reads only commands, never your group's chatter.

## Honest limits

- This is **not an edge on price.** Oil reacts to big news in seconds; a news-reading bot is often late, and it tells you when that's the case rather than pretending otherwise.
- Surprises are unpredictable by definition — no tool front-runs them.
- The positioning snapshot is **weekly and lagged** — a rough reference, not live.
- It's an **awareness tool**, not a signal service, and not financial advice.

## License

MIT — see [LICENSE](LICENSE).
