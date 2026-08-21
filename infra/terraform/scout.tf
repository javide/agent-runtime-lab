resource "aws_cloudwatch_log_group" "scout" {
  name              = "/aws/lambda/${local.name_prefix}-scout"
  retention_in_days = 7
}

resource "aws_lambda_function" "scout" {
  function_name    = "${local.name_prefix}-scout"
  description      = "Searches YouTube and invokes AgentCore only for actionable candidates"
  architectures    = ["arm64"]
  filename         = local.scout_package
  source_code_hash = filebase64sha256(local.scout_package)
  handler          = "handler.lambda_handler"
  runtime          = "python3.12"
  role             = aws_iam_role.scout.arn
  memory_size      = 256
  timeout          = 120

  environment {
    variables = {
      AGENT_RUNTIME_ARN        = aws_bedrockagentcore_agent_runtime.video_digest.agent_runtime_arn
      PRIVATE_CONFIG_PARAMETER = var.private_config_parameter
      STATE_TABLE_NAME         = aws_dynamodb_table.state.name
      LOOKBACK_HOURS           = "72"
      MAX_CANDIDATES           = "10"
    }
  }

  depends_on = [aws_cloudwatch_log_group.scout, aws_iam_role_policy.scout]
}
