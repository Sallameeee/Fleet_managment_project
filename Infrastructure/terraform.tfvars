name               = "fleet-management"
aws_region         = "eu-north-1"
vpc_cidr           = "10.42.0.0/16"
public_subnet_cidr = "10.42.1.0/24"
instance_type      = "t3.medium"
key_name           = "test"
ami_id             = "ami-05b026c6eac63e77b"

# IPv4 sources allowed to connect over SSH.
ssh_cidrs = ["197.45.244.16/32"]

# Set both IDs to use an existing approved network in the configured AWS region.
# existing_network = {
#   subnet_id         = "subnet-..."
#   security_group_id = "sg-..."
# }

environment       = "staging"
github_repository = "Sallameeee/Fleet_managment_project"
deploy_branches   = ["staging"]
