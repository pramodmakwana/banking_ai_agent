variable "name" {
  description = "Same value as `name` in infra/ec2. The role can touch only servers tagged Project = this name."
  type        = string
  default     = "banking-ai-agent"
}

variable "region" {
  description = "Same region as infra/ec2."
  type        = string
  default     = "eu-north-1"
}

variable "github_subject" {
  description = <<-EOT
    The only GitHub identity that may assume the role: this repository, running a job in the
    "production" environment. Repositories created after 15 July 2026 use GitHub's format
    with permanent owner and repository IDs, so a deleted and re-registered name cannot
    take over the role.
  EOT
  type        = string
  default     = "repo:pramodmakwana@133479083/banking_ai_agent@1498313385:environment:production"
  validation {
    condition     = !strcontains(var.github_subject, "*")
    error_message = "Wildcards would let other branches or repositories deploy."
  }
}

variable "create_provider" {
  description = "Set to false if this AWS account already has the GitHub OIDC provider (one is allowed per account)."
  type        = bool
  default     = true
}
