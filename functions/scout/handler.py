"""Daily, deterministic scout that gates expensive AgentCore/model work."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import boto3
from botocore.exceptions import ClientError

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)
ACTIONABLE_STATUSES = {"DISCOVERED", "READY"}


@dataclass(frozen=True)
class ScoutConfig:
    youtube_api_key: str
    search_topic: str


@dataclass(frozen=True)
class Services:
    ssm: Any
    table: Any
    agentcore: Any


def _services() -> Services:
    return Services(
        ssm=boto3.client("ssm"),
        table=boto3.resource("dynamodb").Table(os.environ["STATE_TABLE_NAME"]),
        agentcore=boto3.client("bedrock-agentcore"),
    )


def load_config(ssm: Any, parameter_name: str) -> ScoutConfig:
    """Load only the fields needed by the scout without exposing their values."""

    response = ssm.get_parameter(Name=parameter_name, WithDecryption=True)
    raw = json.loads(response["Parameter"]["Value"])
    api_key = str(raw.get("youtube_api_key", "")).strip()
    topic = str(raw.get("search_topic", "")).strip()
    if not api_key or not topic:
        raise RuntimeError("private configuration is missing required scout fields")
    return ScoutConfig(youtube_api_key=api_key, search_topic=topic)


def _scheduled_time(event: dict[str, Any]) -> datetime:
    raw = str(event.get("scheduled_at", "")).strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def search_youtube(
    config: ScoutConfig,
    *,
    published_after: datetime,
    max_results: int,
    opener: Callable[..., Any] = urlopen,
) -> list[dict[str, str]]:
    """Search public metadata once, sanitizing all external errors before logging."""

    query = urlencode(
        {
            "part": "snippet",
            "type": "video",
            "order": "date",
            "maxResults": max_results,
            "publishedAfter": published_after.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "q": config.search_topic,
            "key": config.youtube_api_key,
        }
    )
    request = Request(
        f"https://www.googleapis.com/youtube/v3/search?{query}",
        headers={"Accept": "application/json", "User-Agent": "agent-runtime-lab/1.0"},
    )
    try:
        with opener(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RuntimeError(f"YouTube search failed with HTTP status {error.code}") from None
    except URLError:
        raise RuntimeError("YouTube search failed because the endpoint was unavailable") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("YouTube search returned an invalid response") from None

    candidates: list[dict[str, str]] = []
    for item in payload.get("items", []):
        video_id = str(item.get("id", {}).get("videoId", ""))
        snippet = item.get("snippet", {})
        if len(video_id) != 11 or not all(character.isalnum() or character in "-_" for character in video_id):
            continue
        title = str(snippet.get("title", "")).strip()
        published_at = str(snippet.get("publishedAt", "")).strip()
        if not title or not published_at:
            continue
        candidates.append(
            {
                "video_id": video_id,
                "title": title[:300],
                "description": str(snippet.get("description", "")).strip()[:1_000],
                "channel_title": str(snippet.get("channelTitle", "")).strip()[:200],
                "published_at": published_at[:40],
            }
        )
    return candidates


def _json_number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _candidate_from_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "video_id": str(item["video_id"]),
        "title": str(item["title"])[:300],
        "description": str(item.get("description", ""))[:1_000],
        "channel_title": str(item.get("channel_title", ""))[:200],
        "published_at": str(item["published_at"])[:40],
        "status": str(item.get("status", "DISCOVERED")),
        "summary": str(item["summary"])[:600] if item.get("summary") else None,
        "confidence": _json_number(item.get("confidence")),
    }


def list_actionable(table: Any, *, limit: int) -> list[dict[str, Any]]:
    """Recover previously discovered/ready work before searching for more."""

    results: list[dict[str, Any]] = []
    start_key: dict[str, Any] | None = None
    while len(results) < limit:
        arguments: dict[str, Any] = {
            "FilterExpression": "#status IN (:discovered, :ready)",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {":discovered": "DISCOVERED", ":ready": "READY"},
        }
        if start_key:
            arguments["ExclusiveStartKey"] = start_key
        response = table.scan(**arguments)
        for item in response.get("Items", []):
            results.append(_candidate_from_item(item))
            if len(results) >= limit:
                break
        start_key = response.get("LastEvaluatedKey")
        if not start_key:
            break
    return results


def discover_candidate(table: Any, candidate: dict[str, str], *, now: datetime) -> dict[str, Any] | None:
    """Create a durable DISCOVERED record or recover its actionable existing state."""

    existing = table.get_item(Key={"video_id": candidate["video_id"]}, ConsistentRead=True).get("Item")
    if existing:
        return _candidate_from_item(existing) if existing.get("status") in ACTIONABLE_STATUSES else None

    item: dict[str, Any] = {
        **candidate,
        "status": "DISCOVERED",
        "discovered_at": now.astimezone(UTC).isoformat(),
        "expires_at": int((now + timedelta(days=90)).timestamp()),
    }
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(video_id)")
        return _candidate_from_item(item)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
    raced = table.get_item(Key={"video_id": candidate["video_id"]}, ConsistentRead=True).get("Item")
    return _candidate_from_item(raced) if raced and raced.get("status") in ACTIONABLE_STATUSES else None


def invoke_agentcore(
    client: Any,
    runtime_arn: str,
    *,
    execution_id: str,
    scheduled_at: str,
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Invoke the runtime synchronously so scheduler retries see failures."""

    session_hash = hashlib.sha256(execution_id.encode(), usedforsecurity=False).hexdigest()
    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        runtimeSessionId=f"daily-{session_hash}",
        qualifier="DEFAULT",
        contentType="application/json",
        accept="application/json",
        payload=json.dumps(
            {
                "job": "assess_video_candidates",
                "execution_id": execution_id,
                "scheduled_at": scheduled_at,
                "candidates": candidates,
            }
        ).encode(),
    )
    result = json.loads(response["response"].read())
    if result.get("status") not in {"sent", "already_sent", "no_relevant", "delivery_uncertain"}:
        raise RuntimeError("AgentCore returned an unexpected job status")
    return result


def run(event: dict[str, Any], services: Services) -> dict[str, Any]:
    """Execute one cost-gated scout run."""

    max_candidates = min(10, max(1, int(os.getenv("MAX_CANDIDATES", "10"))))
    lookback_hours = min(168, max(1, int(os.getenv("LOOKBACK_HOURS", "72"))))
    now = _scheduled_time(event)
    scheduled_at = now.isoformat().replace("+00:00", "Z")
    execution_id = str(event.get("execution_id") or scheduled_at)
    config = load_config(services.ssm, os.environ["PRIVATE_CONFIG_PARAMETER"])

    actionable = {item["video_id"]: item for item in list_actionable(services.table, limit=max_candidates)}
    # Always perform the daily search, even when a delivery backlog already fills
    # this run's bounded AgentCore batch. Fresh results remain durable for tomorrow.
    fresh = search_youtube(
        config,
        published_after=now - timedelta(hours=lookback_hours),
        max_results=max_candidates,
    )
    for candidate in fresh:
        discovered = discover_candidate(services.table, candidate, now=now)
        if discovered and len(actionable) < max_candidates:
            actionable[discovered["video_id"]] = discovered

    candidates = list(actionable.values())[:max_candidates]
    if not candidates:
        LOGGER.info("scout_completed status=no_candidates")
        return {"status": "no_candidates", "candidate_count": 0}

    result = invoke_agentcore(
        services.agentcore,
        os.environ["AGENT_RUNTIME_ARN"],
        execution_id=execution_id,
        scheduled_at=scheduled_at,
        candidates=candidates,
    )
    LOGGER.info(
        "scout_completed status=%s candidate_count=%d relevant_count=%d",
        result["status"],
        result["candidate_count"],
        result["relevant_count"],
    )
    return result


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """AWS Lambda handler; context is intentionally not logged."""

    del context
    return run(event, _services())
