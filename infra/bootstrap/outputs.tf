output "deploy_role_arn" {
  description = "Store as the protected GitHub environment secret AWS_DEPLOY_ROLE_ARN."
  value       = aws_iam_role.github_deploy.arn
}

output "terraform_state_bucket" {
  description = "Remote state bucket used by the deployment workflow."
  value       = aws_s3_bucket.terraform_state.id
}
