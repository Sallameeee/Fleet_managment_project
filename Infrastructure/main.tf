terraform {
  required_version = ">= 1.5"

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
      Project = var.name
    }
  }
}

module "network" {
  count  = var.existing_network == null ? 1 : 0
  source = "./modules/network"

  name               = var.name
  vpc_cidr           = var.vpc_cidr
  public_subnet_cidr = var.public_subnet_cidr
  ssh_cidrs          = var.ssh_cidrs
  public_tcp_ports   = toset([80, 443, var.backend_port, var.dashboard_port])
}

moved {
  from = module.network
  to   = module.network[0]
}

locals {
  subnet_id         = var.existing_network == null ? module.network[0].public_subnet_id : var.existing_network.subnet_id
  security_group_id = var.existing_network == null ? module.network[0].security_group_id : var.existing_network.security_group_id
}

module "ec2" {
  source = "./modules/ec2"

  name              = var.name
  ami_id            = var.ami_id
  subnet_id         = local.subnet_id
  security_group_id = local.security_group_id
  instance_type     = var.instance_type
  key_name          = var.key_name
}
