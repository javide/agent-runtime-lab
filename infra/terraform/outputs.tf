output "agent_runtime_arn" {
  description = "AgentCore Runtime ARN."
  value       = aws_bedrockagentcore_agent_runtime.video_digest.agent_runtime_arn
}

output "state_table_name" {
  description = "DynamoDB state table."
  value       = aws_dynamodb_table.state.name
}

output "schedule_name" {
  description = "EventBridge Scheduler schedule."
  value       = aws_scheduler_schedule.daily.name
}

output "scheduler_dlq_url" {
  description = "Dead-letter queue for exhausted scheduler retries."
  value       = aws_sqs_queue.scheduler_dlq.url
}
