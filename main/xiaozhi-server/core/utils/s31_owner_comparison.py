"""Save one explicitly requested comparison of the next recognized S31 utterance."""

import asyncio
import base64
from dataclasses import dataclass
import re
import time

import httpx
from core.utils.s31_owner_voiceprint import threshold_for


ID = re.compile(r"[0-9a-f]{32}")
CLAIM_SECONDS = 65


@dataclass(frozen=True)
class SelectedComparison:
    manager_url: str
    headers: dict
    subject: dict
    claim: asyncio.Task
    expires: float


def arm_on_wake(conn):
    owner = getattr(conn, "s31_owner_voiceprint", None)
    if not (owner and getattr(conn, "s31_quality_session", False) and conn._signed_s31_voice()
            and not conn.need_bind and not conn.stop_event.is_set()):
        return
    manager = conn.config.get("manager-api", {})
    if not isinstance(manager.get("url"), str) or not manager.get("secret"):
        return
    previous = getattr(conn, "s31_owner_comparison", None)
    if previous and previous.expires > time.monotonic():
        return
    url = manager["url"].rstrip("/") + "/config/s31-owner-comparison"
    headers = {"Authorization": "Bearer " + manager["secret"]}
    subject = {"mac": str(conn.device_id).lower(), "revision": conn.device_credential_revision,
               "speakerId": owner.speaker_id}
    claim = asyncio.create_task(_claim(url, headers, subject))
    conn.s31_owner_comparison = SelectedComparison(url, headers, subject, claim,
                                                    time.monotonic() + CLAIM_SECONDS)


async def _claim(url, headers, subject):
    try:
        async with httpx.AsyncClient(timeout=.75, trust_env=False, follow_redirects=False) as client:
            response = await client.post(url + "/claim", headers=headers, json=subject)
            if response.status_code == 200:
                value = response.json()
                identifier = value.get("data") if isinstance(value, dict) and value.get("code") == 0 else None
                if isinstance(identifier, str) and ID.fullmatch(identifier):
                    return identifier
    except (httpx.HTTPError, ValueError):
        pass
    return None


def save_requested_comparison(conn, owner, comparison, wav):
    selected = getattr(conn, "s31_owner_comparison", None)
    if selected is None or not 32044 <= len(wav) <= 384044:
        return False
    conn.s31_owner_comparison = None
    if selected.expires <= time.monotonic() or selected.subject["speakerId"] != owner.speaker_id:
        return False
    if selected.claim.done() and not selected.claim.result():
        return False
    asyncio.create_task(_finish(conn.logger, selected, comparison, wav))
    return True


async def _finish(logger, selected, comparison, wav):
    identifier = await selected.claim
    if identifier is None:
        return
    body = {**selected.subject, "requestId": identifier, "outcome": comparison.outcome,
            "score": comparison.score, "threshold": threshold_for(selected.subject["mac"]),
            "audio": base64.b64encode(wav).decode("ascii")}
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False, follow_redirects=False) as client:
            response = await client.post(selected.manager_url + "/complete", headers=selected.headers, json=body)
            value = response.json() if response.status_code == 200 else None
            if isinstance(value, dict) and value.get("code") == 0 and value.get("data") is True:
                logger.bind(tag=__name__).info("S31_OWNER_COMPARISON_SAVED outcome={}", comparison.outcome)
                return
    except (ValueError, httpx.HTTPError):
        pass
    logger.bind(tag=__name__).warning("S31_OWNER_COMPARISON_SAVE_FAILED")
