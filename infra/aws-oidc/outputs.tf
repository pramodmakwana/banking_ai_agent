output "role_arn" {
  description = "Save this as the AWS_ROLE_ARN variable of the GitHub environment `production`."
  value       = aws_iam_role.deploy.arn
}

output "region" {
  description = "Save this as the AWS_REGION variable."
  value       = var.region
}
