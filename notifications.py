"""
Web Push notifications - this is what lets the PWA receive alerts even when
it's closed/backgrounded, on Android, iOS (16.4+, added to home screen via
Safari), and desktop browsers alike. Uses the standard Web Push protocol via
VAPID, so no Google/Apple-specific push service credentials are needed.

Setup (one-time):
    pip install pywebpush py-vapid
    vapid --gen                      # generates private_key.pem / public_key.pem
    python -c "from py_vapid import Vapid02; v=Vapid02(); v.from_file('private_key.pem'); print(v.public_key)"
Put the resulting keys in your .env (see .env.example: VAPID_PRIVATE_KEY,
VAPID_PUBLIC_KEY, VAPID_CLAIM_EMAIL). The PWA's app.js uses the SAME public
key when calling pushManager.subscribe().

Subscriptions are persisted to a small JSON file so they survive restarts;
for anything beyond single-user personal use, swap this for a real table.
"""
import os
import json
import logging
from pathlib import Path
from typing import List, Dict

log = logging.getLogger("panther-ai.notifications")

try:
    from pywebpush import webpush, WebPushException
except ImportError:
    webpush = None
    WebPushException = Exception

SUBSCRIPTIONS_PATH = Path(os.getenv("PANTHER_SUBSCRIPTIONS_PATH", "push_subscriptions.json"))

VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY")
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY")
VAPID_CLAIM_EMAIL = os.getenv("VAPID_CLAIM_EMAIL", "mailto:you@example.com")


def _load_subscriptions() -> List[Dict]:
    if not SUBSCRIPTIONS_PATH.exists():
        return []
    try:
        return json.loads(SUBSCRIPTIONS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def _save_subscriptions(subs: List[Dict]) -> None:
    SUBSCRIPTIONS_PATH.write_text(json.dumps(subs, indent=2))


def add_subscription(subscription: Dict) -> None:
    subs = _load_subscriptions()
    if not any(s.get("endpoint") == subscription.get("endpoint") for s in subs):
        subs.append(subscription)
        _save_subscriptions(subs)


def remove_subscription(endpoint: str) -> None:
    subs = [s for s in _load_subscriptions() if s.get("endpoint") != endpoint]
    _save_subscriptions(subs)


def send_push_to_all(title: str, body: str, url: str = "/") -> None:
    """Best-effort fan-out: a dead/expired subscription is removed rather
    than allowed to repeatedly error on every future notification."""
    if webpush is None:
        log.warning("pywebpush not installed - notification not sent: %s / %s", title, body)
        return
    if not (VAPID_PRIVATE_KEY and VAPID_PUBLIC_KEY):
        log.warning("VAPID keys not configured - notification not sent: %s / %s", title, body)
        return

    payload = json.dumps({"title": title, "body": body, "url": url})
    subs = _load_subscriptions()
    still_valid = []
    for sub in subs:
        try:
            webpush(
                subscription_info=sub,
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_CLAIM_EMAIL},
            )
            still_valid.append(sub)
        except WebPushException as e:
            log.warning(f"Push failed for one subscription (dropping it): {e}")
    if len(still_valid) != len(subs):
        _save_subscriptions(still_valid)
