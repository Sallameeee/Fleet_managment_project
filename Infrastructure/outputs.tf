output "aws_region" {
  value = var.aws_region
}

output "instance_id" {
  value = module.ec2.instance_id
}

output "public_ip" {
  description = "Fixed (Elastic) IP. Point the domain's A record here once you have one."
  value       = module.ec2.public_ip
}

output "security_group_id" {
  value = local.security_group_id
}

output "ssm_prefix" {
  description = "Parameter Store path for this environment's settings (deploy/put-params.sh)."
  value       = local.ssm_prefix
}

output "log_group" {
  value = aws_cloudwatch_log_group.app.name
}

output "app_url" {
  value = var.site_address == "" ? "http://${module.ec2.public_ip}" : "https://${var.site_address}"
}

output "github_actions_variables" {
  description = "Set these as GitHub repository variables (Settings -> Secrets and variables -> Actions -> Variables)."
  value = {
    AWS_REGION          = var.aws_region
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.github_deploy.arn
    DEPLOY_BUCKET       = aws_s3_bucket.deploy.bucket
    DEPLOY_INSTANCE_ID  = module.ec2.instance_id
    DEPLOY_SSM_PREFIX   = local.ssm_prefix
  }
}
