variable "name" {
  description = "Name prefix for infrastructure resources."
  type        = string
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
  description = "IPv4 CIDRs allowed to connect over SSH, including the deployment runner's egress CIDR."
  type        = set(string)
}

variable "key_name" {
  description = "Name of an existing EC2 key pair in this region for SSH access."
  type        = string
  nullable    = false
}

variable "instance_type" {
  description = "x86_64 EC2 instance type."
  type        = string
}

variable "ami_id" {
  description = "Organization-approved standard Amazon Linux 2023 x86_64 AMI ID in aws_region."
  type        = string
  nullable    = false
}

variable "backend_port" {
  description = "Public host port for the backend container."
  type        = number
}

variable "dashboard_port" {
  description = "Public host port for the dashboard container."
  type        = number
}
