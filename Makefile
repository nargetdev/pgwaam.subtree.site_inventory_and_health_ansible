# pgwaam ansible inventory + health checks
.PHONY: help inventory check reachability ssh-ping graph clean

help:
	@echo "targets:"
	@echo "  make inventory     regenerate inventory/hosts.yml from edge-devices.toml"
	@echo "  make check         ansible-inventory --graph (sanity-check parsing)"
	@echo "  make reachability  ICMP+TCP probe + SSH ping (GREEN/RED report)"
	@echo "  make ssh-ping      SSH ping the ssh_hosts only"
	@echo "  make graph         show the group/host tree"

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

graph:
	ansible-inventory --graph --vars
