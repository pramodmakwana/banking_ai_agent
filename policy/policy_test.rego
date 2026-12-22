# Unit tests: each rule must reject a bad input and accept a good one. Run: conftest verify
package policy_test

import rego.v1

digest := "sha256:0000000000000000000000000000000000000000000000000000000000000000"

from(image) := {"Cmd": "from", "Value": [image], "Stage": 0}

user(u) := {"Cmd": "user", "Value": [u], "Stage": 0}

test_dockerfile_good if count(data.dockerfile.deny) == 0 with input as [from(concat("@", ["python", digest])), user("10001")]

test_dockerfile_unpinned_and_root if count(data.dockerfile.deny) == 2 with input as [from("python:3.12"), user("root")]

test_dockerfile_no_user if count(data.dockerfile.deny) == 1 with input as [from(concat("@", ["python", digest]))]

hardened := {"read_only": true, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}

test_compose_good if count(data.compose.deny) == 0 with input as {"services": {"backend": object.union(hardened, {"ports": ["127.0.0.1:8000:8000"]})}}

test_compose_open_port if count(data.compose.deny) == 1 with input as {"services": {"backend": object.union(hardened, {"ports": ["8000:8000"]})}}

test_compose_not_hardened if count(data.compose.deny) == 3 with input as {"services": {"worker": {}}}

test_compose_unpinned_image if count(data.compose.deny) == 1 with input as {"services": {"redis": {"image": "redis:7"}}}

sha := "0123456789012345678901234567890123456789"

workflow(step, extra) := {
	"on": {"push": {}},
	"permissions": {"contents": "read"},
	"jobs": {"a": object.union({"timeout-minutes": 5, "steps": [step]}, extra)},
}

test_workflow_good if count(data.workflows.deny) == 0 with input as workflow({"uses": concat("@", ["actions/checkout", sha])}, {})

test_workflow_tag if count(data.workflows.deny) == 1 with input as workflow({"uses": "actions/checkout@v4"}, {})

test_workflow_aws_needs_environment if {
	step := {"uses": concat("@", ["aws-actions/configure-aws-credentials", sha])}
	count(data.workflows.deny) == 1 with input as workflow(step, {})
	count(data.workflows.deny) == 0 with input as workflow(step, {"environment": "production"})
}

test_workflow_static_keys if count(data.workflows.deny) == 1 with input as workflow({"run": "x", "with": {"aws-access-key-id": "x"}}, {})

test_workflow_pull_request_target if count(data.workflows.deny) == 1 with input as object.union(workflow({"run": "x"}, {}), {"on": {"pull_request_target": null}})

test_workflow_no_permissions if count(data.workflows.deny) == 1 with input as object.remove(workflow({"run": "x"}, {}), ["permissions"])

test_terraform_database if count(data.terraform.deny) == 1 with input as {"resource": {"aws_db_instance": {"x": [{"storage_encrypted": true, "publicly_accessible": true}]}}}

test_terraform_ssh_open if count(data.terraform.deny) == 1 with input as {"resource": {"aws_security_group": {"x": [{"ingress": [{"from_port": 22, "cidr_blocks": ["0.0.0.0/0"]}]}]}}}

test_terraform_https_open_is_fine if count(data.terraform.deny) == 0 with input as {"resource": {"aws_security_group": {"x": [{"ingress": [{"from_port": 443, "cidr_blocks": ["0.0.0.0/0"]}]}]}}}

test_terraform_iam if {
	count(data.terraform.deny) == 1 with input as {"data": {"aws_iam_policy_document": {"x": [{"statement": [{"actions": ["s3:*"]}]}]}}}
	count(data.terraform.deny) == 1 with input as {"resource": {"aws_iam_access_key": {"x": [{}]}}}
}

test_terraform_region if count(data.terraform.deny) == 1 with input as {"variable": {"region": [{"default": "us-east-1"}]}}

test_kubernetes_bad_deployment if count(data.kubernetes.deny) == 6 with input as {
	"kind": "Deployment", "metadata": {"name": "x"},
	"spec": {"template": {"spec": {"containers": [{"name": "c", "image": "nginx"}]}}},
}

test_kubernetes_secret_and_rbac if {
	count(data.kubernetes.deny) == 1 with input as {"kind": "Secret", "metadata": {"name": "x"}}
	count(data.kubernetes.deny) == 1 with input as {"kind": "Role", "metadata": {"name": "x"}, "rules": [{"verbs": ["*"], "resources": ["pods"], "apiGroups": [""]}]}
	count(data.kubernetes.deny) == 1 with input as {"kind": "Role", "metadata": {"name": "x"}, "rules": [{"verbs": ["get"], "resources": ["secrets"], "apiGroups": [""]}]}
}
