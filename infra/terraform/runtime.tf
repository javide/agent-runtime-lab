resource "aws_bedrockagentcore_agent_runtime" "video_digest" {
  agent_runtime_name = "VideoDigestLab_VideoDigestAgent"
  description        = "Cost-gated Strands agent that assesses YouTube search candidates"
  role_arn           = aws_iam_role.runtime.arn

  agent_runtime_artifact {
    code_configuration {
      entry_point = ["main.py"]
      runtime     = "PYTHON_3_12"
      code {
        s3 {
          bucket = aws_s3_object.agent_package.bucket
          prefix = aws_s3_object.agent_package.key
        }
      }
    }
  }

  network_configuration {
    network_mode = "PUBLIC"
  }

  protocol_configuration {
    server_protocol = "HTTP"
  }

  lifecycle_configuration {
    idle_runtime_session_timeout = 60
    max_lifetime                 = 300
  }

  environment_variables = {
    PRIVATE_CONFIG_PARAMETER = var.private_config_parameter
    STATE_TABLE_NAME         = aws_dynamodb_table.state.name
    MODEL_ID                 = "amazon.nova-micro-v1:0"
    MIN_RELEVANCE_CONFIDENCE = "0.70"
    STATE_RETENTION_DAYS     = "90"
  }

  depends_on = [aws_iam_role_policy.runtime]
}
