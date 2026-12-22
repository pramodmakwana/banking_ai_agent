# METADATA
# description: Container images are built from pinned bases and do not run as root.
package dockerfile

import rego.v1

stages contains name if {
	some cmd in input
	cmd.Cmd == "from"
	count(cmd.Value) == 3
	name := lower(cmd.Value[2])
}

deny contains msg if {
	some cmd in input
	cmd.Cmd == "from"
	image := cmd.Value[0]
	not lower(image) in stages
	not regex.match(`@sha256:[0-9a-f]{64}$`, image)
	msg := sprintf("Base image %q is not pinned by sha256 digest", [image])
}

last_stage := max([cmd.Stage | some cmd in input])

final_users := [cmd.Value[0] | some cmd in input; cmd.Cmd == "user"; cmd.Stage == last_stage]

deny contains "The final stage never sets USER, so the container runs as root" if count(final_users) == 0

deny contains msg if {
	count(final_users) > 0
	user := final_users[count(final_users) - 1]
	regex.match(`^(root|0)(:.*)?$`, user)
	msg := sprintf("The container runs as %q", [user])
}

deny contains "Use COPY instead of ADD with a URL" if {
	some cmd in input
	cmd.Cmd == "add"
	some value in cmd.Value
	startswith(lower(value), "http")
}
