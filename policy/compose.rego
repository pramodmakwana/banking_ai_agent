# METADATA
# description: The local stack is locked down and reachable only from this computer.
package compose

import rego.v1

app_services := {"backend", "worker", "frontend"}

deny contains msg if {
	some name, service in input.services
	some port in service.ports
	not startswith(port, "127.0.0.1:")
	msg := sprintf("%s publishes %q on every network interface; prefix it with 127.0.0.1:", [name, port])
}

deny contains msg if {
	some name, service in input.services
	service.privileged == true
	msg := sprintf("%s is privileged", [name])
}

deny contains msg if {
	some name in app_services
	service := input.services[name]
	not service.read_only == true
	msg := sprintf("%s needs a read-only root filesystem", [name])
}

deny contains msg if {
	some name in app_services
	service := input.services[name]
	not "ALL" in object.get(service, "cap_drop", [])
	msg := sprintf("%s must drop all Linux capabilities", [name])
}

deny contains msg if {
	some name in app_services
	service := input.services[name]
	not "no-new-privileges:true" in object.get(service, "security_opt", [])
	msg := sprintf("%s must set no-new-privileges", [name])
}

# An image taken from a variable is the operator's choice (MinIO).
deny contains msg if {
	some name, service in input.services
	not startswith(service.image, "${")
	not contains(service.image, "@sha256:")
	msg := sprintf("%s uses image %q without a sha256 digest", [name, service.image])
}
