variable "name" {
  description = "Name for the server and its resources. The start and stop scripts find the server by this name."
  type        = string
  default     = "banking-ai-agent"
}

variable "region" {
  description = "AWS region. eu-west-1 is Ireland; us-east-1 is about 10% cheaper."
  type        = string
  default     = "eu-west-1"
}

variable "instance_type" {
  description = <<-EOT
    Server size. m7i-flex.large (2 vCPU, 8 GB, about USD 0.107/hour in eu-west-1) is
    allowed on the AWS Free plan. On a paid plan, t3.xlarge (4 vCPU, 16 GB, about
    USD 0.18/hour) answers about twice as fast. Graviton types (t4g, m7g, c7g) work too.
  EOT
  type        = string
  default     = "m7i-flex.large"
}

variable "use_spot" {
  description = "Run as a Spot instance (about 55% cheaper; AWS can stop it when it needs the capacity). Not available on the Free plan."
  type        = bool
  default     = false
}

variable "disk_gb" {
  description = "Disk size in GB. You pay for it even while the server is stopped (about USD 0.09 per GB-month)."
  type        = number
  default     = 30
}

variable "swap_gb" {
  description = "Swap file size in GB, so a 7B model fits next to the app on an 8 GB server."
  type        = number
  default     = 4
}

variable "chat_model" {
  description = "Ollama chat model. qwen2.5:3b is faster on small servers; qwen2.5:7b gives better answers."
  type        = string
  default     = "qwen2.5:7b"
}

variable "embed_model" {
  description = "Ollama embedding model (768 dimensions, to match the database)."
  type        = string
  default     = "nomic-embed-text"
}

variable "demo_password" {
  description = "Password for the demo users (analyst@northbridge.example and the others). Letters, digits, dot, dash, underscore; 12 or more."
  type        = string
  sensitive   = true
  validation {
    condition     = can(regex("^[A-Za-z0-9._-]{12,}$", var.demo_password))
    error_message = "Use at least 12 letters, digits, dots, dashes or underscores."
  }
}

variable "allow_my_ip" {
  description = "Let the computer that runs terraform apply open the app. Run apply again when your home IP changes."
  type        = bool
  default     = true
}

variable "allowed_cidrs" {
  description = "More addresses that may open the app, e.g. [\"0.0.0.0/0\"] for everyone during a live demo."
  type        = list(string)
  default     = []
}

variable "precompute_demo" {
  description = "On first boot, let the agents investigate every demo case so results are ready (adds 1 to 2 hours to the first setup)."
  type        = bool
  default     = true
}

variable "idle_stop_minutes" {
  description = "Stop the server after this many minutes with CPU under idle_cpu_percent. 0 turns this off."
  type        = number
  default     = 60
}

variable "idle_cpu_percent" {
  description = "Average CPU below which the server counts as idle."
  type        = number
  default     = 5
}

variable "max_hours_per_start" {
  description = "Hard limit: the server shuts itself down this many hours after each start. 0 turns this off."
  type        = number
  default     = 3
}

variable "alert_email" {
  description = "Email for the budget alerts. Empty skips them."
  type        = string
  default     = ""
}

variable "budget_alerts_usd" {
  description = "Send an email when this month's AWS usage (before credits) passes each amount."
  type        = list(number)
  default     = [10, 50]
}

variable "repo_url" {
  description = "Git repository the server deploys."
  type        = string
  default     = "https://github.com/pramodmakwana/banking_ai_agent.git"
}

variable "git_ref" {
  description = "Branch or tag to deploy."
  type        = string
  default     = "main"
}
