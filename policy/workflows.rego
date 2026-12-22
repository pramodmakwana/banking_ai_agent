# METADATA
# description: Pipelines use pinned actions, least privilege and no stored cloud keys.
package workflows

import rego.v1

steps contains {"job": job, "step": step} if {
	some job, spec in input.jobs
	some step in spec.steps
}

deny contains msg if {
	some s in steps
	uses := s.step.uses
	not startswith(uses, "./")
	not regex.match(`@[0-9a-f]{40}$`, uses)
	msg := sprintf("%s: action %q is not pinned to a commit SHA", [s.job, uses])
}

deny contains "Set top-level permissions; the default token is too powerful" if not input.permissions

deny contains "Top-level permissions may only be read; grant write per job" if {
	some value in input.permissions
	value == "write"
}

deny contains "permissions: write-all is not allowed" if input.permissions == "write-all"

# Conftest reads the YAML key `on` as "on" or as true, depending on the parser.
triggers := object.get(input, "on", object.get(input, "true", {}))

deny contains "pull_request_target runs untrusted code with secrets" if {
	some name, _ in triggers
	name == "pull_request_target"
}

deny contains "pull_request_target runs untrusted code with secrets" if "pull_request_target" in triggers

deny contains msg if {
	some s in steps
	some key in ["aws-access-key-id", "aws-secret-access-key"]
	s.step["with"][key]
	msg := sprintf("%s: stored AWS keys are not allowed; use OIDC (role-to-assume)", [s.job])
}

deny contains msg if {
	some job, spec in input.jobs
	not spec["timeout-minutes"]
	msg := sprintf("%s has no timeout-minutes", [job])
}

deny contains msg if {
	some job, spec in input.jobs
	some s in spec.steps
	startswith(object.get(s, "uses", ""), "aws-actions/configure-aws-credentials@")
	not spec.environment
	msg := sprintf("%s signs in to AWS without a protected environment", [job])
}
