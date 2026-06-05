# pgwaam ansible inventory + health checks
.PHONY: help inventory check reachability ssh-ping graph deploy-daemon restart-daemon validate-heartbeat validate-ros2-image imx708-pub flash-firmware mcp-site-manager clean

help:
	@echo "targets:"
	@echo "  make inventory          regenerate inventory/hosts.yml from edge-devices.toml"
	@echo "  make check              ansible-inventory --graph (sanity-check parsing)"
	@echo "  make reachability       ICMP+TCP probe + SSH ping (GREEN/RED report)"
	@echo "  make ssh-ping           SSH ping the ssh_hosts only"
	@echo "  make graph              show the group/host tree"
	@echo "  make deploy-daemon      install+enable the zenoh DSLR daemon on the raspberry_pi group"
	@echo "  make validate-heartbeat subscribe to MQTT, GREEN/RED heartbeat per provisioned Pi"
	@echo "  make validate-ros2-image plain-zenoh subscribe, GREEN/RED rgb8 Image per camera Pi"
	@echo "  make imx708-pub         publish LIVE downsampled rgb8 IMX708 frames (id1-cm5)"
	@echo "  make restart-daemon     restart the zenoh daemon systemd unit (use ARGS='--limit <pi>')"
	@echo "  make flash-firmware     GREENFIELD esp32 firmware flash (guarded; use ARGS=...)"
	@echo "  make mcp-site-manager   run the site-manager control-plane MCP server (stdio)"

# Regenerate the committed inventory from the TOML source of truth.
# Honors PGWAAM_STATE_DIR; pass TOML=/path/to/edge-devices.toml to override.
inventory:
	uv run python scripts/generate_inventory.py $(if $(TOML),--toml $(TOML),)

check:
	ansible-inventory --graph >/dev/null && echo "inventory OK"

reachability:
	scripts/check_reachability.sh $(ARGS)

ssh-ping:
	ansible-playbook playbooks/ssh_ping.yml $(ARGS)

# Provision the rpi_zenoh_ros2_daemon onto the Pis and validate the heartbeat.
deploy-daemon:
	ansible-playbook playbooks/deploy_daemon.yml $(ARGS)

# Restart the already-installed daemon systemd unit (no re-install). Scope with
# ARGS='--limit <pi>'; add --check for a dry-run. Fronted by the MCP restart_daemon tool.
restart-daemon:
	ansible-playbook playbooks/restart_daemon.yml $(ARGS)

validate-heartbeat:
	ansible-playbook playbooks/validate_heartbeat.yml $(ARGS)

# Validate the native rmw_zenoh ROS 2 Image path per camera-capable Pi (plain
# zenoh subscribe + rosbags CDR decode). See docs/ros2-image-path.md.
validate-ros2-image:
	ansible-playbook playbooks/validate_ros2_image.yml $(ARGS)

# Publish LIVE downsampled rgb8 IMX708 frames over rmw_zenoh (default id1-cm5).
# See docs/imx708-live-frames.md. Validate with `make validate-ros2-image`.
imx708-pub:
	ansible-playbook playbooks/run_imx708_pub.yml $(ARGS)

# GREENFIELD esp32 firmware flash. Guarded: single device, --check by default.
# e.g. make flash-firmware ARGS="--limit xiao-139 --check -e '{...}'"
# Prefer driving this through the MCP flash_firmware tool (extra confirm gate).
flash-firmware:
	ansible-playbook playbooks/flash_firmware.yml $(ARGS)

# Run the site-manager control-plane MCP server (stdio). See mcp_site_manager/README.md.
mcp-site-manager:
	uv run --project mcp_site_manager python -m mcp_site_manager

graph:
	ansible-inventory --graph --vars
