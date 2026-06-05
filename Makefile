# pgwaam ansible inventory + health checks
.PHONY: help inventory check reachability ssh-ping graph deploy-daemon validate-heartbeat validate-ros2-image imx708-pub imx708-provision clean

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
	@echo "  make imx708-pub         publish LIVE rgb8 IMX708 frames (ad-hoc tmux run)"
	@echo "  make imx708-provision   install the IMX708 raw publisher as a systemd service + tmux monitor"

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

# Validate the native rmw_zenoh ROS 2 Image path per camera-capable Pi (plain
# zenoh subscribe + rosbags CDR decode). See docs/ros2-image-path.md.
validate-ros2-image:
	ansible-playbook playbooks/validate_ros2_image.yml $(ARGS)

# Publish LIVE rgb8 IMX708 frames over rmw_zenoh — ad-hoc tmux run (imx708 group).
# See docs/imx708-live-frames.md. Validate with `make validate-ros2-image`.
imx708-pub:
	ansible-playbook playbooks/run_imx708_pub.yml $(ARGS)

# Provision the IMX708 raw publisher as a persistent systemd service + a
# read-only ZENOH_DAEMON__LOGS tmux monitor (survives reboot). Frees the Pi's
# existing camera owner (see inventory/host_vars/<host>.yml).
imx708-provision:
	ansible-playbook playbooks/provision_imx708_pub.yml $(ARGS)

graph:
	ansible-inventory --graph --vars
