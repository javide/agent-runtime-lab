variable "aws_region" {
  description = "AWS Region for all application resources."
  type        = string
  default     = "ap-southeast-2"
}

variable "environment" {
  description = "Short environment name used in tags."
  type        = string
  default     = "prod"
}

variable "private_config_parameter" {
  description = "Name of the separately managed SSM SecureString."
  type        = string
  default     = "/agent-runtime-lab/prod/private-config"
}

variable "agent_package_path" {
  description = "Path to the prebuilt AgentCore CodeZip artifact."
  type        = string
  default     = "../../.artifacts/agent-runtime.zip"
}

variable "scout_package_path" {
  description = "Path to the prebuilt Lambda ZIP artifact."
  type        = string
  default     = "../../.artifacts/scout.zip"
}
