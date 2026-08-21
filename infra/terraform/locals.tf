data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  name_prefix          = "agent-runtime-lab"
  state_table_name     = "${local.name_prefix}-video-state"
  artifact_bucket_name = "${local.name_prefix}-artifacts-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  agent_package        = abspath("${path.module}/${var.agent_package_path}")
  scout_package        = abspath("${path.module}/${var.scout_package_path}")
  private_config_arn   = "arn:${data.aws_partition.current.partition}:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${trimprefix(var.private_config_parameter, "/")}"
  runtime_log_arn      = "arn:${data.aws_partition.current.partition}:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*"
}
