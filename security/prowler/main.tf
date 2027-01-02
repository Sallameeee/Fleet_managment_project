# A read-only AWS role for Prowler, used from GitHub Actions without stored keys.
# Separate from Infrastructure/ on purpose: applied by a person, once per account.
# Steps: security/prowler/README.md
terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "aws_region" {
  type = string
}

variable "github_repository" {
  description = "owner/repo that may use the role."
  type        = string
}

variable "create_github_oidc_provider" {
  description = "An AWS account can have only one GitHub provider. False if it already exists."
  type        = bool
}

provider "aws" {
  region = var.aws_region
}

locals {
  issuer = "token.actions.githubusercontent.com"
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_github_oidc_provider ? 1 : 0
  url            = "https://${local.issuer}"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_github_oidc_provider ? 0 : 1
  url   = "https://${local.issuer}"
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [one(concat(aws_iam_openid_connect_provider.github[*].arn, data.aws_iam_openid_connect_provider.github[*].arn))]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.issuer}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.issuer}:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "prowler" {
  name                 = "routemind-prowler-readonly"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

# AWS's own audit policies: they read settings, not the data inside services.
resource "aws_iam_role_policy_attachment" "prowler" {
  for_each   = toset(["SecurityAudit", "job-function/ViewOnlyAccess"])
  role       = aws_iam_role.prowler.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}

output "role_arn" {
  description = "Save as the GitHub repository variable AWS_PROWLER_ROLE_ARN."
  value       = aws_iam_role.prowler.arn
}
