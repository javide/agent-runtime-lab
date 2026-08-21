# Operations

## Trigger a test run

After deployment, use the Lambda console to invoke `agent-runtime-lab-scout` with:

```json
{}
```

The handler uses the current UTC time when scheduler metadata is absent. Do not paste private values
into the test event. A run that finds no candidates returns `no_candidates`; one with candidates
returns counts and a delivery status, never the private topic or address.

## Diagnose failures

- Check `/aws/lambda/agent-runtime-lab-scout` for sanitized status/error messages.
- Inspect the EventBridge Scheduler DLQ for an invocation that exhausted two retries.
- Inspect AgentCore Runtime logs for `job_completed` counts and status.
- Inspect DynamoDB statuses. `READY` will retry email without another model call.
- Treat `DELIVERY_UNCERTAIN` manually: determine whether SES accepted the prior message, then update
  or delete only the affected candidate/digest records.

Avoid logging or copying the decrypted SSM parameter during diagnosis.

## Rotate or change private settings

Rerun the interactive helper:

```bash
app/VideoDigestAgent/.venv/bin/python scripts/configure_private_config.py \
  --region ap-southeast-2
```

No application deployment is needed. If changing the sender, verify the new SES identity first. A
topic change can encounter old state keyed by video ID; clear the table if you want a clean semantic
history, understanding that old matches may then be emailed again.

## Teardown

Initialize the same remote backend described in the deployment guide, review the exact destroy plan,
and then destroy the application resources:

```bash
app/VideoDigestAgent/.venv/bin/python scripts/build_packages.py
terraform -chdir=infra/terraform plan -destroy -out=destroy.tfplan
terraform -chdir=infra/terraform apply destroy.tfplan
```

Terraform requires the package files even during destroy because their hashes are part of the
configuration. The DynamoDB table is not recoverable afterward unless you created a separate backup.

Separately remove these only when no other project depends on them:

- `/agent-runtime-lab/prod/private-config` from SSM Parameter Store;
- SES email/domain identities created for this POC;
- the OIDC deployment role/provider and remote-state bucket owned by `infra/bootstrap`.

The bootstrap state bucket has `prevent_destroy = true`. Remove that guard only after the application
state is no longer needed and after confirming the OIDC provider is not shared by another project.
