"""Daily, deterministic scout that gates expensive AgentCore/model work."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from itertools import batched
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.config import Config
from botocore.exceptions import ClientError

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)
ACTIONABLE_STATUSES = {"DISCOVERED", "READY"}
MAX_TOPICS = 16
MAX_DIGEST_CANDIDATES = 160
MAX_SHORT_DURATION_SECONDS = 180
YOUTUBE_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")


@dataclass(frozen=True)
class ScoutConfig:
    youtube_api_key: str
    search_topics: tuple[str, ...]


@dataclass(frozen=True)
class Services:
    ssm: Any
    table: Any
    agentcore: Any


def _services() -> Services:
    return Services(
        ssm=boto3.client("ssm"),
        table=boto3.resource("dynamodb").Table(os.environ["STATE_TABLE_NAME"]),
        agentcore=boto3.client(
            "bedrock-agentcore",
            config=Config(connect_timeout=5, read_timeout=240, retries={"total_max_attempts": 1}),
        ),
    )


def load_config(ssm: Any, parameter_name: str) -> ScoutConfig:
    """Load only the fields needed by the scout without exposing their values."""

    response = ssm.get_parameter(Name=parameter_name, WithDecryption=True)
    raw = json.loads(response["Parameter"]["Value"])
    api_key = raw.get("youtube_api_key")
    primary = raw.get("search_topic")
    additional = raw.get("additional_search_topics", [])
    if not isinstance(api_key, str) or not api_key.strip() or not isinstance(additional, list):
        raise RuntimeError("private configuration is missing required scout fields")
    if len(additional) >= MAX_TOPICS:
        raise RuntimeError("private configuration contains too many search topics")
    topics: dict[str, str] = {}
    for topic in [primary, *additional]:
        if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 300:
            raise RuntimeError("private configuration contains an invalid search topic")
        topics.setdefault(topic.strip().casefold(), topic.strip())
    return ScoutConfig(youtube_api_key=api_key.strip(), search_topics=tuple(topics.values()))


def _scheduled_time(event: dict[str, Any]) -> datetime:
    raw = str(event.get("scheduled_at", "")).strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _youtube_items(endpoint: str, params: dict[str, str | int], opener: Callable[..., Any]) -> list[dict[str, Any]]:
    operation = "search" if endpoint == "search" else "video details lookup"
    request = Request(
        f"https://www.googleapis.com/youtube/v3/{endpoint}?{urlencode(params)}",
        headers={"Accept": "application/json", "User-Agent": "agent-runtime-lab/1.0"},
    )
    try:
        with opener(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RuntimeError(f"YouTube {operation} failed with HTTP status {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError(f"YouTube {operation} failed because the endpoint was unavailable") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"YouTube {operation} returned an invalid response") from None
    items = payload.get("items", []) if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise TypeError(f"YouTube {operation} returned an invalid response")
    return items


def search_youtube(
    topic: str,
    *,
    api_key: str,
    published_after: datetime,
    max_results: int,
    opener: Callable[..., Any] = urlopen,
) -> list[dict[str, str]]:
    """Search public metadata once, without pagination."""

    items = _youtube_items(
        "search",
        {
            "part": "snippet",
            "type": "video",
            "order": "date",
            "maxResults": max_results,
            "publishedAfter": published_after.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "q": topic,
            "key": api_key,
        },
        opener,
    )

    candidates: list[dict[str, str]] = []
    for item in items:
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


def _is_short(item: dict[str, Any]) -> bool | None:
    duration = (item.get("contentDetails") or {}).get("duration")
    match = YOUTUBE_DURATION.fullmatch(duration) if isinstance(duration, str) else None
    if not match:
        return None
    days, hours, minutes, seconds = (int(value or 0) for value in match.groups())
    total_seconds = days * 86_400 + hours * 3_600 + minutes * 60 + seconds
    if total_seconds == 0:
        return None
    if total_seconds > MAX_SHORT_DURATION_SECONDS:
        return False

    player = item.get("player") or {}
    try:
        width = int(player.get("embedWidth", 0))
        height = int(player.get("embedHeight", 0))
    except (TypeError, ValueError):
        return True
    # A video of three minutes or less needs a known landscape ratio to pass.
    if width <= 0 or height <= 0:
        return True
    return width <= height


def classify_shorts(
    video_ids: list[str], *, api_key: str, opener: Callable[..., Any] = urlopen
) -> dict[str, bool]:
    """Look up duration and aspect ratio in batches; leave unavailable videos unclassified."""

    result: dict[str, bool] = {}
    for batch in batched(video_ids, 50):
        items = _youtube_items(
            "videos",
            {
                "part": "contentDetails,player",
                "fields": "items(id,contentDetails/duration,player(embedWidth,embedHeight))",
                "id": ",".join(batch),
                "maxWidth": 1024,
                "maxHeight": 1024,
                "key": api_key,
            },
            opener,
        )
        for item in items:
            video_id = item.get("id")
            if video_id in batch and (is_short := _is_short(item)) is not None:
                result[video_id] = is_short
    return result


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
    """Recover work and suppress videos covered by successful or uncertain sends."""

    results: list[dict[str, Any]] = []
    claimed_ids: set[str] = set()
    start_key: dict[str, Any] | None = None
    while True:
        arguments: dict[str, Any] = {
            "ConsistentRead": True,
            "FilterExpression": "#status IN (:discovered, :ready) OR begins_with(video_id, :digest)",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {
                ":discovered": "DISCOVERED",
                ":ready": "READY",
                ":digest": "DIGEST#DAY#",
            },
        }
        if start_key:
            arguments["ExclusiveStartKey"] = start_key
        response = table.scan(**arguments)
        for item in response.get("Items", []):
            if item["status"] in ACTIONABLE_STATUSES:
                results.append(_candidate_from_item(item))
            else:
                claimed_ids.update(item["candidate_ids"])
        start_key = response.get("LastEvaluatedKey")
        if not start_key:
            break
    actionable = [item for item in results if item["video_id"] not in claimed_ids]
    return sorted(actionable, key=lambda item: item["published_at"])[:limit]


def discover_candidate(table: Any, candidate: dict[str, str], *, now: datetime) -> None:
    """Create a durable DISCOVERED record if the video has never been seen."""

    item: dict[str, Any] = {
        **candidate,
        "status": "DISCOVERED",
        "discovered_at": now.astimezone(UTC).isoformat(),
        "expires_at": int((now + timedelta(days=90)).timestamp()),
    }
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(video_id)")
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise


def exclude_short(table: Any, video_id: str) -> None:
    """Record the exclusion without changing any candidate that has already been processed."""

    try:
        table.update_item(
            Key={"video_id": video_id},
            UpdateExpression="SET #status = :excluded",
            ConditionExpression=Attr("status").is_in(sorted(ACTIONABLE_STATUSES)),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":excluded": "EXCLUDED_SHORT"},
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        pass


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

    lookback_hours = min(168, max(1, int(os.getenv("LOOKBACK_HOURS", "72"))))
    now = _scheduled_time(event)
    scheduled_at = now.isoformat().replace("+00:00", "Z")
    execution_id = str(event.get("execution_id") or scheduled_at)
    config = load_config(services.ssm, os.environ["PRIVATE_CONFIG_PARAMETER"])

    search = partial(
        search_youtube,
        api_key=config.youtube_api_key,
        published_after=now - timedelta(hours=lookback_hours),
        max_results=10 if len(config.search_topics) == 1 else 5,
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        fresh = {
            candidate["video_id"]: candidate
            for page in pool.map(search, config.search_topics)
            for candidate in page
        }
    for candidate in fresh.values():
        discover_candidate(services.table, candidate, now=now)

    pending = list_actionable(services.table, limit=MAX_DIGEST_CANDIDATES)
    formats = classify_shorts([item["video_id"] for item in pending], api_key=config.youtube_api_key)
    candidates = []
    for item in pending:
        video_id = item["video_id"]
        is_short = formats.get(video_id)
        if is_short is True:
            exclude_short(services.table, video_id)
        elif is_short is False:
            candidates.append(item)
    if pending:
        LOGGER.info(
            "scout_video_filter shorts_excluded=%d metadata_unavailable=%d",
            sum(formats.values()),
            len(pending) - len(formats),
        )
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
