# Cost-gated YouTube research agent

A small, production-shaped proof of concept using the [Strands Agents SDK](https://strandsagents.com/)
on [Amazon Bedrock AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html).
Every morning at 07:30 Melbourne time it searches YouTube for privately configured subjects,
uses an agent to reject incidental matches, and emails one combined digest through Amazon SES
when it finds relevant videos.

No real topic, email address, API key, AWS account ID, or long-lived AWS credential belongs in
this repository. The manual verification workflows check the future public tree for common leaks.

## Is this really an agent use case?

The surrounding automation is deliberately deterministic. Scheduling, API access, deduplication,
state transitions, and email delivery do not need an LLM. The Strands agent has one narrow job:
judge whether ambiguous title/description metadata is substantively about a monitored subject and
produce a cautious structured summary.

If simple keyword matching is accurate enough for your subject, AgentCore is unnecessary and a
single Lambda is the better production design. For a learning portfolio, this version demonstrates
AgentCore packaging/runtime, Strands structured output, prompt-injection boundaries, cost gating,
stateful retries, IaC, and secretless GitHub deployment without pretending every step needs an agent.

## Architecture

```mermaid
flowchart LR
    S[EventBridge Scheduler<br/>07:30 Australia/Melbourne] --> L[Scout Lambda]
    L --> Y[YouTube Data API v3]
    L <--> D[(DynamoDB state)]
    L -->|only actionable candidates| R[AgentCore Runtime]
    R --> B[Strands + Nova Micro]
    R <--> D
    R --> E[Amazon SES]
    P[SSM Standard SecureString] -. private runtime config .-> L
    P -. private runtime config .-> R
    G[GitHub Actions OIDC] --> T[Terraform]
```

The scout performs one `search.list` request per configured subject, looking back 72 hours to
tolerate missed schedules. It combines results by video ID, filters likely Shorts using YouTube's
duration and aspect-ratio metadata, and assesses eligible videos in batches. It sends at most one
digest per Melbourne day. AgentCore is never invoked when there are no eligible videos.

Read [the design and trade-offs](docs/architecture.md) for the state machine, failure semantics,
security choices, and cost controls.

## Prerequisites

This POC currently targets `ap-southeast-2` (Sydney). Use that Region for Bedrock, AgentCore, SES,
SSM, and the Terraform deployment unless you deliberately update every Region reference.

### Local tools

- [Python 3.12](https://www.python.org/downloads/). The application is deliberately pinned to the
  same Python version used by AgentCore Runtime.
- [uv](https://docs.astral.sh/uv/getting-started/installation/) for locked Python environments and
  reproducible ARM64 deployment ZIPs.
- [Terraform](https://developer.hashicorp.com/terraform/install) `>= 1.10, < 2.0`.
- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html),
  authenticated to the target AWS account.
- [GitHub CLI](https://cli.github.com/) for deriving the repository's exact OIDC subject. You can
  obtain the same information through the GitHub API if you prefer.
- Git and a personal GitHub repository. The owner-only workflow guards assume the repository owner
  is a user account, not an organization.

Confirm the tools before starting:

```bash
python3 --version
uv --version
terraform version
aws --version
gh --version
```

### Accounts and service setup

- An AWS account where your bootstrap identity can create S3 buckets, IAM roles and policies, an
  IAM OIDC provider, and the application resources declared under `infra/`.
- Amazon Bedrock access to `amazon.nova-micro-v1:0` in Sydney. Confirm the model can be invoked in
  the account before relying on the scheduled run.
- Amazon SES in Sydney. A sender identity must be verified. While SES is in its sandbox, the
  recipient must also be verified.
- A Google Cloud project with YouTube Data API v3 enabled and an API key restricted to that API.
  Public metadata searches need an API key but do not need a YouTube OAuth user grant.
- A GitHub public repository whose only write/admin user is the owner. Remove unneeded collaborators
  and GitHub Apps with Contents or Actions write access.
- An AWS Budget and billing alert. The design avoids always-on infrastructure, but AgentCore,
  Bedrock, YouTube quota, Lambda, DynamoDB, S3, Scheduler, SQS, SSM, logs, and SES still have quotas
  or potential charges.

Do not put the search topic, email addresses, YouTube key, AWS credentials, account ID, or generated
Terraform state in Git, GitHub variables, workflow inputs, or Terraform variable files.

## Deploy

Deployment has two parts: a one-time local bootstrap establishes GitHub-to-AWS trust and remote
Terraform state; the owner-triggered GitHub workflow then deploys the application. GitHub stores no
long-lived AWS access key.

### 1. Authenticate locally

Use a trusted AWS administrator session. AWS IAM Identity Center/SSO or another short-lived session
is preferable to a long-lived access key.

```bash
aws sts get-caller-identity
gh auth status
```

Check that the AWS CLI reports the intended account and that GitHub CLI is authenticated as the
repository owner. Do not copy the command output into this repository.

### 2. Install and verify the Python project

From the repository root:

```bash
uv sync --project app/VideoDigestAgent --extra dev --locked
app/VideoDigestAgent/.venv/bin/pytest tests
app/VideoDigestAgent/.venv/bin/ruff check app functions scripts tests
app/VideoDigestAgent/.venv/bin/python scripts/check_public_tree.py
app/VideoDigestAgent/.venv/bin/python scripts/check_workflow_security.py
```

The last two commands fail if they find common credentials/private identifiers or a workflow that
can run automatically or without the repository-owner guards.

### 3. Store the private runtime configuration

Run the interactive helper. It hides the answers, writes them directly to one SSM Parameter Store
**Standard SecureString**, and can request the SES email-verification messages:

```bash
app/VideoDigestAgent/.venv/bin/python scripts/configure_private_config.py \
  --region ap-southeast-2 \
  --request-ses-verification
```

It prompts for:

1. the primary private YouTube search topic;
2. the recipient email address;
3. the verified SES sender address (press Enter to reuse the recipient); and
4. the YouTube Data API v3 key.

Complete every verification email sent by SES. The parameter is stored at
`/agent-runtime-lab/prod/private-config`. It is intentionally managed outside Terraform so its value
never enters Terraform state or GitHub. It only needs to exist before the first scout invocation,
not before Terraform creates the infrastructure.

To add up to 15 more subjects, put one name per line in a local `private-topics.txt` file at the
repository root. Git ignores this file. Append those names while preserving your current primary
subject, addresses, and API key:

```bash
app/VideoDigestAgent/.venv/bin/python scripts/configure_private_config.py \
  --add-topics-from private-topics.txt
```

The helper adds the names to `additional_search_topics` in the existing SecureString.

### 4. Derive the GitHub OIDC subject

Replace the placeholders with the public repository owner and name:

```bash
gh api repos/YOUR_GITHUB_OWNER/YOUR_REPOSITORY \
  --jq '"repo:\(.owner.login)@\(.owner.id)/\(.name)@\(.id):environment:production"'
```

Keep the resulting line available for the next step. Some repositories created before GitHub's
immutable-subject rollout may still use
`repo:YOUR_GITHUB_OWNER/YOUR_REPOSITORY:environment:production`; see the
[detailed OIDC notes](docs/deployment.md) before choosing the legacy form.

### 5. Bootstrap Terraform state and GitHub OIDC

Initialize and apply the separate bootstrap configuration locally:

```bash
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap apply
```

Terraform prompts for `github_subject`; paste the value from the previous step and review the plan
before approving it. The bootstrap creates:

- a private, encrypted, versioned S3 bucket for application Terraform state;
- the GitHub Actions OIDC provider, unless the account already has it; and
- a deployment role trusted only by this repository's protected `production` environment.

An AWS account can have only one OIDC provider for GitHub's standard token URL. If one already
exists, rerun the apply with its ARN supplied locally:

```bash
terraform -chdir=infra/bootstrap apply \
  -var='existing_github_oidc_provider_arn=EXISTING_PROVIDER_ARN'
```

Do not commit a `.tfvars` file containing account-specific identifiers. Back up the local bootstrap
state securely; it owns the remote-state bucket and GitHub deployment role.

Read the two bootstrap outputs:

```bash
terraform -chdir=infra/bootstrap output deploy_role_arn
terraform -chdir=infra/bootstrap output terraform_state_bucket
```

### 6. Configure the GitHub repository

In **Settings → Environments**:

1. create an environment named `production`;
2. restrict deployment branches to the default branch;
3. enable appropriate protection rules when your GitHub plan supports them; if you require a
   reviewer, ensure the owner is allowed to approve their own deployment; and
4. add environment secret `AWS_DEPLOY_ROLE_ARN` with the `deploy_role_arn` output.

The role ARN is an identifier, not a credential. Do not add the private topic, email addresses,
YouTube key, AWS access keys, or the SSM value to GitHub.

Also inspect **Settings → Collaborators** and installed GitHub Apps. The workflow files permit only
manual dispatch, and their jobs execute only for the repository owner. Keeping the owner as the only
writer prevents someone else from replacing those workflow files. Pull requests and pushes never
trigger Actions in this repository.

### 7. Deploy from GitHub Actions

Commit and push the trusted code to the default branch. Then, while signed in as the repository
owner:

1. open **Actions → CI → Run workflow** and confirm the manual verification workflow succeeds;
2. open **Actions → Deploy to AWS → Run workflow**;
3. select the trusted default branch and start the workflow; and
4. approve the protected `production` environment if prompted.

The deployment workflow reruns all tests and security checks, creates deterministic Python ARM64
ZIPs, obtains short-lived AWS credentials through OIDC, initializes encrypted S3 state with native
state locking, saves a Terraform plan, and applies that exact plan.

### 8. Verify the deployment

The workflow should finish with Terraform outputs for the AgentCore runtime, state table, schedule,
and scheduler DLQ. EventBridge Scheduler will invoke the scout every day at 07:30 in the
`Australia/Melbourne` timezone.

For an immediate end-to-end test, invoke `agent-runtime-lab-scout` from the Lambda console with an
empty JSON event (`{}`). This performs a real YouTube search and may invoke Bedrock/AgentCore and
send an email. It returns only status and counts; it must not return the private configuration.

If the test fails, check:

- `/aws/lambda/agent-runtime-lab-scout` in CloudWatch Logs;
- the AgentCore Runtime logs;
- that the SSM parameter exists in Sydney;
- SES verification/sandbox status;
- Nova Micro access in the account; and
- the Scheduler dead-letter queue URL returned by Terraform.

See [operations](docs/operations.md) for retries, `DELIVERY_UNCERTAIN`, configuration changes, and
teardown. Updating the topics, addresses, or YouTube key only requires rerunning the SSM
helper; it does not require a Terraform deployment.

## Local verification

```bash
app/VideoDigestAgent/.venv/bin/pytest tests
app/VideoDigestAgent/.venv/bin/ruff check app functions scripts tests
app/VideoDigestAgent/.venv/bin/python scripts/check_public_tree.py
app/VideoDigestAgent/.venv/bin/python scripts/check_workflow_security.py
app/VideoDigestAgent/.venv/bin/python scripts/build_packages.py

terraform fmt -check -recursive infra
terraform -chdir=infra/terraform init -backend=false
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform test
```

The AWS provider is pinned because native AgentCore CodeZip support is recent. Review provider
release notes and a saved Terraform plan before upgrading it.

## Repository map

- `app/VideoDigestAgent/` — AgentCore entrypoint and Strands agent
- `functions/scout/` — cheap deterministic daily gate
- `infra/terraform/` — native AgentCore and supporting AWS resources
- `infra/bootstrap/` — one-time Terraform state and GitHub OIDC bootstrap
- `tests/` — behavior and infrastructure tests using generic fixtures
- `.github/workflows/` — owner-only manual CI and protected OIDC deployment
- `scripts/` — interactive private configuration and public-tree leak detection

## Teardown

See [operations](docs/operations.md). Destroying the application Terraform state removes its
DynamoDB table, schedule, Lambda, runtime, artifact bucket, and DLQ. The SSM private parameter, SES
identities, remote-state bucket, and GitHub OIDC role are intentionally managed separately.
