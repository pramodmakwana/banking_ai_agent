# METADATA
# description: The admission rules, checked on every pull request before a cluster sees them.
package kubernetes

import rego.v1

name := sprintf("%s/%s", [input.kind, input.metadata.name])

pod := input.spec.template.spec if input.kind in {"Deployment", "StatefulSet", "DaemonSet", "Job"}

containers contains c if some c in pod.containers

containers contains c if some c in pod.initContainers

deny contains sprintf("%s must run as non-root", [name]) if {
	pod
	not pod.securityContext.runAsNonRoot == true
}

deny contains sprintf("%s must not mount a service account token", [name]) if {
	pod
	not pod.automountServiceAccountToken == false
}

deny contains sprintf("%s: container %s needs a read-only root filesystem", [name, c.name]) if {
	some c in containers
	not c.securityContext.readOnlyRootFilesystem == true
}

deny contains sprintf("%s: container %s must drop all capabilities", [name, c.name]) if {
	some c in containers
	not "ALL" in object.get(c, ["securityContext", "capabilities", "drop"], [])
}

deny contains sprintf("%s: container %s needs a memory limit", [name, c.name]) if {
	some c in containers
	not c.resources.limits.memory
}

deny contains sprintf("%s: image %q is not pinned by digest", [name, c.image]) if {
	some c in containers
	not contains(c.image, "@sha256:")
	not regex.match(`^localhost/banking-ai-agent-(backend|frontend):local$`, c.image)
}

deny contains sprintf("%s: commit a Secret template, never a Secret", [name]) if input.kind == "Secret"

deny contains sprintf("%s grants a wildcard", [name]) if {
	input.kind in {"Role", "ClusterRole"}
	some rule in input.rules
	some field in ["verbs", "resources", "apiGroups"]
	"*" in rule[field]
}

deny contains sprintf("%s can read Secrets", [name]) if {
	input.kind in {"Role", "ClusterRole"}
	some rule in input.rules
	"secrets" in rule.resources
}
