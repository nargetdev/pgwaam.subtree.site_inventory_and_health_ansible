# pgwaam ansible inventory + health checks
.PHONY: help inventory check reachability ssh-ping graph deploy-daemon validate-heartbeat clean

help:
	@echo "targets:"
	@echo "  make inventory          regenerate inventory/hosts.yml from edge-devices.toml"
	@echo "  make check              ansible-inventory --graph (sanity-check parsing)"
	@echo "  make reachability       ICMP+TCP probe + SSH ping (GREEN/RED report)"
	@echo "  make ssh-ping           SSH ping the ssh_hosts only"
	@echo "  make graph              show the group/host tree"
	@echo "  make deploy-daemon      install+enable the zenoh DSLR daemon on the raspberry_pi group"
	@echo "  make validate-heartbeat subscribe to MQTT, GREEN/RED heartbeat per provisioned Pi"

# Regenerate the committed inventory from the TOML source of truth.
# Honors PGWAAM_STATE_DIR; pass TOML=/path/to/edge-devices.toml to override.
inventory:
	python3 scripts/generate_inventory.py $(if $(TOML),--toml $(TOML),)

check:
	ansible-inventory --graph >/dev/null && echo "inventory OK"

reachability:
	scripts/check_reachability.sh $(ARGS)

ssh-ping:
	ansible-playbook playbooks/ssh_ping.yml $(ARGS)

# Provision the rpi_zenoh_ros2_daemon onto the Pis and validate the heartbeat.
deploy-daemon:
	ansible-playbook playbooks/deploy_daemon.yml $(ARGS)

validate-heartbeat:
	ansible-playbook playbooks/validate_heartbeat.yml $(ARGS)

graph:
	ansible-inventory --graph --vars
