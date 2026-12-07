output "aws_region" {
  value = var.aws_region
}

output "instance_id" {
  value = module.ec2.instance_id
}

output "public_ip" {
  value = module.ec2.public_ip
}

output "security_group_id" {
  value = local.security_group_id
}

output "github_actions_ssh" {
  description = "Values for the GitHub Actions SSH connection secrets."
  value = {
    EC2_SSH_HOST = module.ec2.public_ip
    EC2_SSH_USER = "ec2-user"
    EC2_SSH_PORT = "22"
  }
}

output "backend_url" {
  description = "Backend URL once the container publishes its configured host port."
  value       = "http://${module.ec2.public_ip}:${var.backend_port}"
}

output "dashboard_url" {
  description = "Dashboard URL once the container publishes its configured host port."
  value       = "http://${module.ec2.public_ip}:${var.dashboard_port}"
}
