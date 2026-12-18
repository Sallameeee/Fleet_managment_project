# Terraform state lives in S3 (encrypted, versioned, locked), not on a laptop.
# Create the bucket once with ./bootstrap, then:
#   terraform init -backend-config=backend.hcl -migrate-state
# backend.hcl is per environment; copy backend.hcl.example.
terraform {
  backend "s3" {}
}
