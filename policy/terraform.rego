# METADATA
# description: Bank rules for infrastructure that generic scanners do not know.
package terraform

import rego.v1

# Conftest's HCL parser gives each block as a list of bodies.
resources contains {"type": type, "name": name, "body": body} if {
	some type, named in input.resource
	some name, bodies in named
	some body in bodies
}

eu_regions := {"eu-west-1", "eu-north-1", "eu-central-1", "eu-west-3", "eu-south-1"}

deny contains msg if {
	some v in input.variable.region
	not v.default in eu_regions
	msg := sprintf("Default region %q is outside the EU", [v.default])
}

deny contains msg if {
	some r in resources
	r.type == "aws_db_instance"
	some field, want in {"storage_encrypted": true, "publicly_accessible": false}
	object.get(r.body, field, null) != want
	msg := sprintf("Database %s: %s must be %v", [r.name, field, want])
}

deny contains msg if {
	some r in resources
	r.type == "aws_s3_bucket"
	not input.resource.aws_s3_bucket_public_access_block[r.name]
	msg := sprintf("Bucket %s has no public access block in the same file", [r.name])
}

deny contains msg if {
	some r in resources
	r.type == "aws_ecr_repository"
	r.body.image_tag_mutability != "IMMUTABLE"
	msg := sprintf("Repository %s lets tags be overwritten", [r.name])
}

world := {"0.0.0.0/0", "::/0"}

deny contains msg if {
	some r in resources
	r.type == "aws_security_group"
	some rule in r.body.ingress
	some cidr in object.get(rule, "cidr_blocks", [])
	cidr in world
	not rule.from_port in {80, 443}
	msg := sprintf("Security group %s opens port %v to the internet", [r.name, rule.from_port])
}

deny contains msg if {
	some r in resources
	r.type in {"aws_iam_user", "aws_iam_access_key"}
	msg := sprintf("%s.%s: long-lived AWS keys are not allowed; use a role", [r.type, r.name])
}

deny contains msg if {
	some name, docs in input.data.aws_iam_policy_document
	some doc in docs
	some statement in doc.statement
	some action in statement.actions
	endswith(action, "*")
	msg := sprintf("IAM policy %s grants the wildcard action %q", [name, action])
}
