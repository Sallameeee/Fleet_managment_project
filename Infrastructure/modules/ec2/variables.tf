variable "name" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "security_group_id" {
  type = string
}

variable "instance_type" {
  type = string
}

variable "ami_id" {
  description = "Standard Amazon Linux 2023 x86_64 AMI ID."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.ami_id))
    error_message = "Supply a valid EC2 AMI ID in the deployment region."
  }
}

variable "key_name" {
  type     = string
  nullable = false

  validation {
    condition     = trimspace(var.key_name) != ""
    error_message = "Supply the name of an existing EC2 key pair."
  }
}
