variable "name" {
  description = "Prefix for every resource."
  type        = string
  default     = "onboarding-agent"
}

variable "region" {
  description = "AWS region. eu-west-1 (Ireland) keeps data in the EU."
  type        = string
  default     = "eu-west-1"
}

variable "image_tag" {
  description = "Tag of the backend and frontend images pushed to ECR. Tags are immutable, so use a new one for every build."
  type        = string
  default     = "v1"
}

variable "certificate_arn" {
  description = "ACM certificate for HTTPS on the load balancer. Empty = HTTP only (demo use)."
  type        = string
  default     = ""
}

variable "agent_mode" {
  description = "rules = no model calls (free). llm = use the hosted models configured in app_env."
  type        = string
  default     = "rules"
}

variable "app_env" {
  description = "Extra plain environment variables for the API and worker, e.g. LLM_DEFAULT_PROVIDER, LLM_STAGE_ASSESS."
  type        = map(string)
  default     = {}
}

variable "openai_api_key" {
  description = "Optional. Stored in SSM Parameter Store as a SecureString."
  type        = string
  default     = ""
  sensitive   = true
}

variable "anthropic_api_key" {
  description = "Optional. Stored in SSM Parameter Store as a SecureString."
  type        = string
  default     = ""
  sensitive   = true
}

variable "langfuse_secret_key" {
  description = "Optional Langfuse secret key for tracing."
  type        = string
  default     = ""
  sensitive   = true
}

variable "langfuse_project_id" {
  description = "Optional Langfuse project ID."
  type        = string
  default     = ""
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}

variable "backend_cpu" {
  type    = number
  default = 1024
}

variable "backend_memory" {
  type    = number
  default = 2048
}
