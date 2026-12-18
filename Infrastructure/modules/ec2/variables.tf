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
  description = "Existing EC2 key pair for SSH, or null when the host is reached only through SSM."
  type        = string
  default     = null
}

variable "instance_profile_name" {
  description = "IAM instance profile: SSM, Parameter Store, CloudWatch and the deploy bundle bucket."
  type        = string
}

variable "volume_size" {
  description = "Root disk size in GB (images, logs, Caddy certificates)."
  type        = number
  default     = 40
}

variable "user_data" {
  description = "Rendered cloud-init script."
  type        = string
}
