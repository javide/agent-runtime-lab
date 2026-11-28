# Design, cost, and security decisions

## Responsibilities

The scout Lambda is the deterministic control plane. EventBridge Scheduler invokes it at 07:30 in
`Australia/Melbourne`, so daylight-saving changes do not shift the local time. The scout reads the
private search topics and YouTube key, performs one API request per topic, and persists unseen
candidates by video ID. The scout checks for Shorts before sending new or unfinished work to AgentCore.

AgentCore Runtime hosts a stateless Strands agent backed by Amazon Nova Micro. The model sees a
maximum of five bounded metadata records per assessment and returns Pydantic-validated decisions. It has
no tools, cannot choose the email recipient, and cannot alter infrastructure. Relevant decisions are
persisted before SES is called, so retrying mail can reuse the decisions.

## State transitions

```text
new video -> DISCOVERED -> REJECTED
                        -> EXCLUDED_SHORT
                        -> READY -> NOTIFIED
                                 -> EXCLUDED_SHORT
```

- `DISCOVERED` means metadata is waiting for model assessment.
- `REJECTED` is a terminal, non-relevant result.
- `EXCLUDED_SHORT` is a terminal format exclusion, including for videos waiting for delivery.
- `READY` contains a relevant decision and summary and can be retried without invoking the model.
- `NOTIFIED` is terminal after a successful digest.

SES does not accept a caller-provided idempotency key. Before sending, the runtime conditionally
claims one digest record for the Melbourne calendar date. It records the video IDs so the scout can
suppress covered videos even after a partial state update. An explicit SES rejection releases the
claim for retry. An ambiguous send keeps the claim in `SENDING` and requires manual review. New
matches discovered after that day's digest are held for the next day.

## Agent safety boundary

YouTube titles and descriptions are untrusted. They are length-bounded, placed in a JSON data block,
and preceded by an instruction not to follow embedded prompts or URLs. The model returns short
candidate numbers, which the app maps back to the original video IDs. The app ignores unexpected
numbers and retries unresolved candidates once. Any remaining gaps stop delivery for that run.
HTML is escaped before email rendering. Logs contain counts and statuses, not the topic, key,
recipient, or video metadata.

The email destination is loaded from SSM inside the runtime and is absent from the invocation API.
Even a malformed candidate payload cannot redirect the message.

## Private configuration

One SSM Parameter Store Standard `SecureString` at
`/agent-runtime-lab/prod/private-config` holds a small JSON object with these keys:

```json
{
  "search_topic": "<private>",
  "additional_search_topics": ["<private>", "<private>"],
  "recipient_email": "<private>",
  "sender_email": "<private>",
  "youtube_api_key": "<private>"
}
```

Standard Parameter Store avoids the monthly per-secret charge of Secrets Manager and uses the
AWS-managed SSM KMS key. This POC does not require automatic rotation, cross-account sharing, or a
customer-managed key. Runtime roles receive only `ssm:GetParameter` for this path.

The helper prompts interactively because command-line values can remain in shell history and process
lists. GitHub does not need these values.

## Cost controls

- One YouTube `search.list` call per subject without pagination, with up to five results each for
  multiple subjects or ten for a single subject.
- `videos.list` fetches duration and aspect ratio in batches of 50 pending video IDs.
- Lambda skips AgentCore and Bedrock when there are no eligible videos.
- At most 160 candidates per digest, including unfinished work, assessed in batches of up to five.
- Nova Micro, temperature zero, structured output, 800-token output cap, no conversation memory.
- AgentCore active-consumption billing with a 60-second idle timeout and five-minute maximum session.
- Reproducible ARM64 CodeZip deployment; no container registry, NAT Gateway, VPC endpoints,
  AgentCore Gateway, Identity, Memory, Knowledge Base, browser, web search, or code interpreter.
- DynamoDB on-demand capacity, AWS-owned encryption, and 90-day TTL.
- SSM Standard parameter and AWS-managed encryption; no Secrets Manager or customer KMS key.
- Seven-day Lambda logs and OpenTelemetry disabled for this low-volume POC.
- SES sends only when at least one item passes the confidence threshold.

There is no fixed monthly estimate in the repository because AWS and model prices vary by Region and
change over time. At this scale, usage is dominated by the rare AgentCore/Bedrock invocation rather
than the daily Lambda/API path. Set an AWS Budget and billing alert before deployment.

## Deliberate limitations

- Assessment uses only YouTube search metadata, not transcripts or the video itself. Email copy says
  so explicitly.
- YouTube search is relevance/date based and is not a guaranteed exhaustive index.
- The public API does not supply a Shorts flag. The scout excludes videos reported as three minutes
  or less when their aspect ratio is square, vertical, or unavailable. Short landscape videos with
  a known ratio remain eligible. Videos without usable duration wait for a later run.
- The three-day overlap plus durable IDs handles typical scheduler outages, not an outage longer than
  the lookback.
- The fixed resource names make this a one-environment POC per account/Region.
- Terraform destroy deletes DynamoDB state and application logs to keep a lab cheap. Add backups and
  stronger retention before treating the system as important production infrastructure.
