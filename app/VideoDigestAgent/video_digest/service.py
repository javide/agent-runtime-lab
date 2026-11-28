"""Application service coordinating assessment, durable state, and delivery."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from itertools import batched
from typing import Any
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config

from .assessment import assess_candidates
from .config import load_private_config
from .delivery import deliver_digest
from .models import CandidateVideo, InvocationPayload, PrivateConfig, VideoDecision
from .state import save_decision, state_table

MELBOURNE = ZoneInfo("Australia/Melbourne")
ASSESSMENT_BATCH_SIZE = 5


def _validated_decisions(
    decisions: list[VideoDecision], candidates: list[CandidateVideo]
) -> dict[str, VideoDecision]:
    expected = {candidate.video_id for candidate in candidates}
    decision_map = {decision.video_id: decision for decision in decisions}
    if len(decision_map) != len(decisions) or set(decision_map) != expected:
        raise RuntimeError("agent decisions did not match the candidate set")
    return decision_map


def run_job(
    raw_payload: dict[str, Any],
    *,
    config_loader: Callable[[], PrivateConfig] = load_private_config,
    table: Any | None = None,
    ses_client: Any | None = None,
    assessor: Callable[[tuple[str, ...], list[CandidateVideo]], list[VideoDecision]] = assess_candidates,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run one bounded AgentCore job and return only non-sensitive metadata."""

    payload = InvocationPayload.model_validate(raw_payload)
    config = config_loader()
    table = table or state_table()
    ses_client = ses_client or boto3.client("sesv2", config=Config(retries={"total_max_attempts": 1}))
    now = now or datetime.now(UTC)
    minimum_confidence = float(os.getenv("MIN_RELEVANCE_CONFIDENCE", "0.70"))

    ready = [candidate for candidate in payload.candidates if candidate.status == "READY"]
    discovered = [candidate for candidate in payload.candidates if candidate.status == "DISCOVERED"]

    if discovered:
        batches = [list(batch) for batch in batched(discovered, ASSESSMENT_BATCH_SIZE)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            decisions = pool.map(partial(assessor, config.search_topics), batches)
            for batch, batch_decisions in zip(batches, decisions, strict=True):
                decision_map = _validated_decisions(batch_decisions, batch)
                for candidate in batch:
                    decision = decision_map[candidate.video_id]
                    newly_ready = save_decision(
                        table,
                        candidate,
                        decision,
                        relevant=decision.relevant and decision.confidence >= minimum_confidence,
                        now=now,
                    )
                    if newly_ready is not None:
                        ready.append(newly_ready)

    if not ready:
        return {
            "status": "no_relevant",
            "candidate_count": len(payload.candidates),
            "relevant_count": 0,
        }

    for candidate in ready:
        if not candidate.summary:
            raise RuntimeError("ready candidate is missing its stored summary")

    digest_date = payload.scheduled_at.astimezone(MELBOURNE).date()
    ready.sort(key=lambda candidate: candidate.published_at, reverse=True)
    delivery_status = deliver_digest(table, ses_client, config, ready, digest_date=digest_date, now=now)
    return {
        "status": delivery_status,
        "candidate_count": len(payload.candidates),
        "relevant_count": len(ready),
    }
