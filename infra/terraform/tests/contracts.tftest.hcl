mock_provider "aws" {
  override_during = plan

  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "111111111111"
    }
  }

  mock_data "aws_partition" {
    defaults = {
      partition = "aws"
    }
  }

  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

run "cost_and_schedule_contract" {
  command = plan

  assert {
    condition     = aws_scheduler_schedule.daily.schedule_expression == "cron(30 7 * * ? *)"
    error_message = "The schedule must run daily at 07:30."
  }

  assert {
    condition     = aws_scheduler_schedule.daily.schedule_expression_timezone == "Australia/Melbourne"
    error_message = "The schedule must remain DST-aware for Melbourne."
  }

  assert {
    condition     = aws_dynamodb_table.state.billing_mode == "PAY_PER_REQUEST"
    error_message = "Low-volume state must use on-demand billing."
  }

  assert {
    condition     = aws_bedrockagentcore_agent_runtime.video_digest.network_configuration[0].network_mode == "PUBLIC"
    error_message = "The POC must not require a paid NAT Gateway or VPC endpoints."
  }

  assert {
    condition     = aws_bedrockagentcore_agent_runtime.video_digest.lifecycle_configuration[0].idle_runtime_session_timeout == 60
    error_message = "AgentCore idle sessions must be short to control cost."
  }

  assert {
    condition     = aws_bedrockagentcore_agent_runtime.video_digest.agent_runtime_artifact[0].code_configuration[0].runtime == "PYTHON_3_12"
    error_message = "The AgentCore workload must use Python rather than Node.js."
  }
}
