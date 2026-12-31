"""Notifications sur le téléphone et l'iPad via ntfy (application gratuite, sans compte)."""
import os

import httpx


def send(title, msg, prio=3):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    try:
        httpx.post(f"https://ntfy.sh/{topic}", content=msg.encode("utf-8"), timeout=10,
                   headers={"Title": title.encode("utf-8"), "Priority": str(prio), "Tags": "chart_with_upwards_trend"})
    except Exception as e:
        print(f"Notification non envoyée : {e}")
