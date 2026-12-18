variable "name" {
  description = "Name prefix for infrastructure resources."
  type        = string
}

variable "environment" {
  description = "Environment name: staging or production. Part of every resource name and the Parameter Store path."
  type        = string
  default     = "staging"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.environment))
    error_message = "Use lowercase letters, digits and hyphens."
  }
}

variable "aws_region" {
  description = "AWS region for the deployment."
  type        = string
}

variable "vpc_cidr" {
  description = "IPv4 CIDR for the VPC."
  type        = string
}

variable "existing_network" {
  description = "Use an approved public subnet and security group in the same VPC instead of creating networking resources."
  type = object({
    subnet_id         = string
    security_group_id = string
  })
  default = null

  validation {
    condition = var.existing_network == null ? true : (
      can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", var.existing_network.subnet_id)) &&
      can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.existing_network.security_group_id))
    )
    error_message = "Supply valid subnet and security group IDs for the existing network."
  }
}

variable "public_subnet_cidr" {
  description = "IPv4 CIDR for the public subnet within the VPC."
  type        = string
}

variable "ssh_cidrs" {
  description = "IPv4 CIDRs allowed to SSH in. Empty (the default) closes port 22: use SSM Session Manager instead."
  type        = set(string)
  default     = []
}

variable "key_name" {
  description = "Existing EC2 key pair for SSH, or null when the host is reached only through SSM."
  type        = string
  default     = null
}

variable "instance_type" {
  description = "x86_64 EC2 instance type. t3.medium (2 vCPU, 4 GB) runs Caddy + dashboard + API."
  type        = string
  default     = "t3.medium"
}

variable "volume_size" {
  description = "Root disk size in GB."
  type        = number
  default     = 40
}

variable "ami_id" {
  description = "Organization-approved standard Amazon Linux 2023 x86_64 AMI ID in aws_region."
  type        = string
  nullable    = false
}

variable "compose_version" {
  description = "Docker Compose plugin release installed on the host."
  type        = string
  default     = "v2.29.7"
}

variable "github_repository" {
  description = "owner/repo allowed to deploy through GitHub Actions OIDC."
  type        = string
}

variable "deploy_branches" {
  description = "Git branches whose workflows may deploy to this environment."
  type        = list(string)
  default     = ["staging"]
}

variable "create_github_oidc_provider" {
  description = "Create the account-wide GitHub OIDC provider. Set false if the account already has one."
  type        = bool
  default     = true
}

variable "site_address" {
  description = "Domain for the app (fleet.example.com), or empty for plain HTTP on the server IP until a domain exists. Informational: the value Caddy uses lives in Parameter Store as SITE_ADDRESS."
  type        = string
  default     = ""
}

variable "alarm_email" {
  description = "Email that receives CloudWatch alarms (confirm the subscription email). Empty: alarms without notification."
  type        = string
  default     = ""
}
