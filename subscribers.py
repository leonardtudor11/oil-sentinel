"""
Subscriber store for the Telegram broadcast.

PII guardrails: we store the MINIMUM — only the Telegram chat ID and the
subscribe timestamp/consent. No names, usernames, or message content. The file
is chmod 600. Deletion (/stop) is immediate and complete (GDPR erasure).
Thread-safe: the command thread writes while the news thread reads.
"""

import os
import json
import threading

import config

_PATH = os.path.join(os.path.dirname(__file__), "subscribers.json")
_LOCK = threading.Lock()


def _load():
    try:
        with open(_PATH) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save(d):
    tmp = _PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, _PATH)  # atomic
    try:
        os.chmod(_PATH, 0o600)  # PII guardrail: owner-only
    except OSError:
        pass


def add(chat_id, now_iso):
    """Returns 'added' | 'already' | 'full'."""
    cid = str(chat_id)
    with _LOCK:
        d = _load()
        if cid in d:
            return "already"
        if len(d) >= config.SUBSCRIBER_MAX:
            return "full"
        d[cid] = {"since": now_iso, "consent": True}
        _save(d)
        return "added"


def remove(chat_id):
    cid = str(chat_id)
    with _LOCK:
        d = _load()
        if cid in d:
            del d[cid]
            _save(d)
            return True
        return False


def chat_ids():
    with _LOCK:
        return list(_load().keys())


def active_chat_ids():
    """Chat IDs that should receive broadcasts (excludes muted subscribers)."""
    with _LOCK:
        return [c for c, v in _load().items() if not v.get("muted")]


def is_subscribed(chat_id):
    with _LOCK:
        return str(chat_id) in _load()


def set_muted(chat_id, muted):
    """Pause/resume alerts without unsubscribing. Returns False if not a sub."""
    cid = str(chat_id)
    with _LOCK:
        d = _load()
        if cid not in d:
            return False
        d[cid]["muted"] = bool(muted)
        _save(d)
        return True


def count():
    with _LOCK:
        return len(_load())


def ensure(chat_id, now_iso):
    """Seed a chat (the owner) so alerts always have at least one recipient."""
    if str(chat_id):
        add(chat_id, now_iso)  # add() is a no-op if already present
