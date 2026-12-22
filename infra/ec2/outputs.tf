output "instance_id" {
  value = aws_instance.server.id
}

output "region" {
  value = var.region
}

output "url" {
  description = "Address right now. It changes after every stop and start; scripts/start.sh prints the new one."
  value       = "https://${aws_instance.server.public_ip}"
}

output "setup_log_command" {
  description = "Paste into a Session Manager shell to follow the first-boot setup."
  value       = "sudo tail -f /var/log/banking-setup.log"
}
