resource "aws_sqs_queue" "scheduler_dlq" {
  name                      = "${local.name_prefix}-scheduler-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_scheduler_schedule" "daily" {
  name                         = "${local.name_prefix}-daily-scout"
  description                  = "Daily YouTube candidate search at 07:30 Australia/Melbourne time"
  schedule_expression          = "cron(30 7 * * ? *)"
  schedule_expression_timezone = "Australia/Melbourne"
  state                        = "ENABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.scout.arn
    role_arn = aws_iam_role.scheduler.arn
    input = jsonencode({
      scheduled_at = "<aws.scheduler.scheduled-time>"
      execution_id = "<aws.scheduler.execution-id>"
    })

    dead_letter_config {
      arn = aws_sqs_queue.scheduler_dlq.arn
    }

    retry_policy {
      maximum_event_age_in_seconds = 3600
      maximum_retry_attempts       = 2
    }
  }

  depends_on = [aws_iam_role_policy.scheduler]
}
