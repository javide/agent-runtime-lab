variable "aws_region" {
  type    = string
  default = "ap-southeast-2"
}

variable "github_subject" {
  description = "Exact GitHub OIDC sub claim for this repository and the production environment."
  type        = string

  validation {
    condition     = startswith(var.github_subject, "repo:") && endswith(var.github_subject, ":environment:production")
    error_message = "Use the exact repository subject ending in :environment:production."
  }
}

variable "existing_github_oidc_provider_arn" {
  description = "Existing GitHub OIDC provider ARN; leave empty to create it."
  type        = string
  default     = ""
}
