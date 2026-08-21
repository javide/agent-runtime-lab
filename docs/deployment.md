# Secretless GitHub Actions deployment with Terraform

GitHub Actions can deploy this repository without stored AWS access keys. GitHub mints an OIDC token
for each job; AWS STS exchanges it for short-lived credentials only when the exact repository and
protected `production` environment match the role trust policy.

The search topic, email addresses, and YouTube API key remain in SSM and never pass through GitHub or
Terraform. The only GitHub environment secret is `AWS_DEPLOY_ROLE_ARN`. A role ARN identifies what
may be assumed; it is not a credential.

## One-time Terraform bootstrap

Run the bootstrap locally with a trusted AWS administrator identity. It creates an encrypted,
versioned S3 state bucket, the GitHub OIDC provider when requested, and a deployment role. Its local
state contains identifiers but no application secrets; `.gitignore` prevents committing it. Back up
that state securely because it owns the bootstrap resources.

1. Derive the exact OIDC subject for the repository. New or renamed GitHub repositories use an
   immutable format containing numeric owner/repository IDs:

   ```bash
   gh api repos/YOUR_GITHUB_OWNER/YOUR_REPOSITORY \
     --jq '"repo:\(.owner.login)@\(.owner.id)/\(.name)@\(.id):environment:production"'
   ```

   If the repository predates GitHub's immutable-subject rollout and has not opted in, use
   `repo:YOUR_GITHUB_OWNER/YOUR_REPOSITORY:environment:production`. Check the repository's Actions
   OIDC settings when unsure.

2. Initialize and apply the bootstrap. Supply the subject interactively so it is not stored in a
   checked-in variable file:

   ```bash
   terraform -chdir=infra/bootstrap init
   terraform -chdir=infra/bootstrap apply
   ```

   Terraform prompts for `github_subject`. If the AWS account already has the standard GitHub OIDC
   provider, pass its ARN without committing it:

   ```bash
   terraform -chdir=infra/bootstrap apply \
     -var='existing_github_oidc_provider_arn=EXISTING_PROVIDER_ARN'
   ```

3. Read the outputs:

   ```bash
   terraform -chdir=infra/bootstrap output deploy_role_arn
   terraform -chdir=infra/bootstrap output terraform_state_bucket
   ```

The deployment role is restricted to the state/artifact buckets, the services this application
manages, and IAM roles named `agent-runtime-lab-*`. It cannot read the private SSM parameter through
its Terraform policy. Runtime access to that parameter is separate and path-scoped.

## One-time GitHub setup

1. Create a repository environment named `production`.
2. Restrict it to the default branch and preferably require approval.
3. Add environment secret `AWS_DEPLOY_ROLE_ARN` with the bootstrap role ARN.
4. Keep Actions permissions restricted.

Run **Actions → Deploy to AWS → Run workflow**. Deployment is manual by design, so a public fork or
ordinary pull request cannot deploy. The workflow:

1. runs Python tests, lint, and the public-tree privacy scan;
2. builds deterministic Linux ZIPs using Python and `uv`;
3. obtains short-lived AWS credentials through OIDC;
4. initializes S3 remote state with native lockfiles;
5. creates a saved Terraform plan and applies that exact plan.

## Public repository Actions policy

Every workflow in this repository accepts only `workflow_dispatch`; there are no `push`,
`pull_request`, `pull_request_target`, `schedule`, `repository_dispatch`, or reusable-workflow
triggers. Every job also requires both `github.actor` and `github.triggering_actor` to equal
`github.repository_owner`. This blocks another user from executing jobs directly or by re-running
an owner's previous run. `scripts/check_workflow_security.py` enforces these invariants.

GitHub requires write access to dispatch a workflow. For a personal public repository, do not grant
write, maintain, or admin access to anyone else, and remove GitHub Apps that have Actions write
permission. GitHub may still record a skipped workflow run if another writer is allowed to dispatch
it; repository YAML cannot prevent creation of that run, only prevent its jobs from executing. An
organization-owned repository can additionally use GitHub's workflow execution protections to
reject unauthorized actors before a run is created.

This policy intentionally means pull requests receive no automatic Actions checks. Review proposed
changes without running their branch, then run the manual CI workflow yourself on a trusted ref.

The state bucket name is derived from the masked caller account ID and Region, so it is not a GitHub
secret. Private application configuration is intentionally absent from Terraform state.

## Preflight checklist

- The private SSM parameter exists in `ap-southeast-2`.
- Sender identity is verified in SES; recipient is also verified while the account is sandboxed.
- Amazon Nova Micro can be invoked in the Region/account.
- The bootstrap state is backed up securely.
- GitHub `production` environment protection is enabled.
- An AWS Budget/billing alert exists.
- The owner-triggered manual CI workflow is green and the public-tree privacy scan passes.

## Why the YouTube API key is still necessary

The system uses the official YouTube Data API `search.list` endpoint. It needs an API key, but not a
user OAuth grant because it reads public metadata only. Restrict the key in Google Cloud to YouTube
Data API v3. IP restrictions are usually impractical for public serverless egress; use the API
restriction, quota limits, and rotation if exposure is suspected.
