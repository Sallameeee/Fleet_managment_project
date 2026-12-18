terraform {
  required_version = ">= 1.10" # S3 backend native locking (use_lockfile)

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = var.name
      Environment = var.environment
    }
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  prefix     = "${var.name}-${var.environment}"
  ssm_prefix = "/${var.name}/${var.environment}"
  log_group  = "/${var.name}/${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  subnet_id         = var.existing_network == null ? module.network[0].public_subnet_id : var.existing_network.subnet_id
  security_group_id = var.existing_network == null ? module.network[0].security_group_id : var.existing_network.security_group_id
}

module "network" {
  count  = var.existing_network == null ? 1 : 0
  source = "./modules/network"

  name               = local.prefix
  vpc_cidr           = var.vpc_cidr
  public_subnet_cidr = var.public_subnet_cidr
  ssh_cidrs          = var.ssh_cidrs
  # Only Caddy is public: 80 (redirects to HTTPS once a domain is set) and 443.
  # The dashboard (3000) and API (8080) are reachable only through it.
  public_tcp_ports = toset([80, 443])
}

moved {
  from = module.network
  to   = module.network[0]
}

module "ec2" {
  source = "./modules/ec2"

  name                  = local.prefix
  ami_id                = var.ami_id
  subnet_id             = local.subnet_id
  security_group_id     = local.security_group_id
  instance_type         = var.instance_type
  key_name              = var.key_name
  volume_size           = var.volume_size
  instance_profile_name = aws_iam_instance_profile.app.name

  user_data = templatefile("${path.module}/modules/ec2/user-data.sh.tftpl", {
    region          = var.aws_region
    log_group       = aws_cloudwatch_log_group.app.name
    compose_version = var.compose_version
  })
}
