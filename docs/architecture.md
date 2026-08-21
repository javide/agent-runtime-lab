# Design, cost, and security decisions

## Responsibilities

The scout Lambda is the deterministic control plane. EventBridge Scheduler invokes it at 07:30 in
`Australia/Melbourne`, so daylight-saving changes do not shift the local time. The scout reads the
private search topic and YouTube key, performs one API request, persists unseen candidates, and
recovers unfinished work. It invokes AgentCore synchronously only when there is work.

AgentCore Runtime hosts a stateless Strands agent backed by Amazon Nova Micro. The model sees a
maximum of ten bounded metadata records and returns Pydantic-validated structured decisions. It has
no tools, cannot choose the email recipient, and cannot alter infrastructure. Relevant decisions are
persisted before SES is called, so a transient mail failure does not pay for a second model call.

## State transitions

```text
new video -> DISCOVERED -> REJECTED
                        -> READY -> NOTIFIED
                                 -> DELIVERY_UNCERTAIN
```

- `DISCOVERED` means metadata is waiting for model assessment.
- `REJECTED` is a terminal, non-relevant result.
- `READY` contains a relevant decision and summary and can be retried without invoking the model.
- `NOTIFIED` is terminal after a successful digest.
- `DELIVERY_UNCERTAIN` is conservative duplicate prevention.

SES does not accept a caller-provided idempotency key. Before sending, the runtime conditionally
claims a digest record derived from the sorted video IDs. A normal SES error removes the claim and is
safe to retry. If the process disappears after SES may have accepted the message but before state is
committed, the next run marks the candidates `DELIVERY_UNCERTAIN` rather than risk repeated mail.
That rare case requires inspecting SES/CloudWatch and updating or removing the affected DynamoDB
records manually.

## Agent safety boundary

YouTube titles and descriptions are untrusted. They are length-bounded, placed in a JSON data block,
and preceded by an instruction not to follow embedded prompts or URLs. The result must include
exactly one decision for every supplied ID; missing, duplicate, or invented IDs fail the run. HTML is
escaped before email rendering. Logs contain counts and statuses, not the topic, key, recipient, or
video metadata.

The email destination is loaded from SSM inside the runtime and is absent from the invocation API.
Even a malformed candidate payload cannot redirect the message.

## Private configuration

One SSM Parameter Store Standard `SecureString` at
`/agent-runtime-lab/prod/private-config` holds a small JSON object with these keys:

```json
{
  "search_topic": "<private>",
  "recipient_email": "<private>",
  "sender_email": "<private>",
  "youtube_api_key": "<private>"
}
```

Standard Parameter Store avoids the monthly per-secret charge of Secrets Manager and uses the
AWS-managed SSM KMS key. This POC does not require automatic rotation, cross-account sharing, or a
customer-managed key. Runtime roles receive only `ssm:GetParameter` for this path.

The helper prompts interactively because command-line values can remain in shell history and process
lists. GitHub does not need these four values at all.

## Cost controls

- One YouTube `search.list` call per day, without pagination.
- Lambda does the empty-result path; AgentCore and Bedrock are skipped.
- At most ten candidates per AgentCore invocation.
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
- The three-day overlap plus durable IDs handles typical scheduler outages, not an outage longer than
  the lookback.
- The fixed resource names make this a one-environment POC per account/Region.
- Terraform destroy deletes DynamoDB state and application logs to keep a lab cheap. Add backups and
  stronger retention before treating the system as important production infrastructure.
