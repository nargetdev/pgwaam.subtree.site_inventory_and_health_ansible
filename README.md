# pgwaam — site inventory & health (Ansible)

An Ansible translation of the photogrammetric-WAAM shop inventory, plus the
**reachability** health check ("can the ansible run talk to every device?").

This implements RED/GREEN validation **(1)** from
[`AGENTS_BACKLOG/ansible_inventory-feat.md`](AGENTS_BACKLOG/ansible_inventory-feat.md).
Runtime-liveness — validation **(2)** — is now provided by the DSLR daemon
provisioning: deploy the `rpi_zenoh_ros2_daemon` runtime to the Pis and prove a
live MQTT heartbeat per Pi. See
[`docs/daemon-provisioning.md`](docs/daemon-provisioning.md). The **native
rmw_zenoh ROS 2 Image path** (downsampled `rgb8` `sensor_msgs/Image` on
`/dslr/<camera_id>/image_raw`) is wired into the same role and validated with a
plain-zenoh + `rosbags` CDR check — see
[`docs/ros2-image-path.md`](docs/ros2-image-path.md) and the canonical router
decision in [`docs/router-topology.md`](docs/router-topology.md). Live IMX708
frames are pushed to that path (raw `rgb8`, downsampled) and validated GREEN on
`id1-cm5` — see [`docs/imx708-live-frames.md`](docs/imx708-live-frames.md).

## Source of truth

The single source of truth is **`edge-devices.toml`** — the collapsed LAN map +
shop inventory for site `photogrammetricwaam-shop` on subnet `172.31.1.0/24`.
The live copy (with real MACs) lives in `$PGWAAM_STATE_DIR`; a redacted
template ships under `inventory_prior/` and is **gitignored on purpose**.

**IPs are derived, never hardcoded:**

```
lan_ip = "<first three octets of subnet>.<octet>"     # 172.31.1.<octet>
```

`scripts/generate_inventory.py` performs that derivation and emits the static,
committed `inventory/hosts.yml`. Regenerate any time the TOML changes:

```bash
make inventory                                  # uses $PGWAAM_STATE_DIR / template
make inventory TOML=/path/to/edge-devices.toml  # explicit source
```

The generator never invents IPs — it computes them from `subnet` + `octet`, so
the committed inventory is fully reproducible from the TOML.

**Host override:** when a device is reached by a name rather than its lease IP,
set `ansible_host` on its `[[edge]]` entry to override the derived address (and
`ssh_user` for the login). For example the `.96` IMX708 Pi is named `notbroken`
and answers as `notbroken@notbroken.local`, so its entry carries
`ansible_host = "notbroken.local"` and `ssh_user = "notbroken"`.

## Layout

```
ansible.cfg                  inventory path, fast-fail SSH timeouts
inventory/
  hosts.yml                  GENERATED — hosts, derived IPs, groups, sensor/service vars
  group_vars/all.yml         probe timeouts + SSH defaults (hand-maintained policy)
  group_vars/raspberry_pi.yml  ros2_publish overrides (router/domain/downsample bounds)
playbooks/
  reachability.yml           ICMP + TCP probe for every device -> GREEN/RED table
  ssh_ping.yml               ansible.builtin.ping (shells) + raw echo (appliances)
  deploy_daemon.yml          install+enable the zenoh DSLR daemon on raspberry_pi
  validate_heartbeat.yml     subscribe to MQTT, GREEN/RED heartbeat per Pi
  validate_ros2_image.yml    plain-zenoh subscribe, GREEN/RED rgb8 Image per camera Pi
  run_imx708_pub.yml         ad-hoc tmux run of the live IMX708 rgb8 publisher
  provision_imx708_pub.yml   install the IMX708 raw publisher as a systemd service + tmux monitor
roles/
  zenoh_daemon/              ship pi_runtime -> venv -> per-host config -> systemd
  imx708_publisher/          IMX708 raw rgb8 publisher as systemd svc + ZENOH_DAEMON__LOGS tmux monitor
scripts/
  generate_inventory.py      TOML -> inventory (the only place IPs are derived)
  check_reachability.sh      runs both playbooks, prints the report
  validate_heartbeat.py      MQTT subscriber + GREEN/RED scorer (mosquitto_sub)
  validate_ros2_image.py     plain-zenoh + rosbags CDR Image scorer (no ROS 2 needed)
  imx708_zenoh_pub.py        capture IMX708 -> publish raw rgb8 Image over rmw_zenoh
docs/
  reachability-report.md     a captured, honest GREEN/RED run
  daemon-provisioning.md     how the DSLR daemon is deployed + validated
  heartbeat-validation-report.md  a captured, honest heartbeat GREEN/RED run
  ros2-image-path.md         native rmw_zenoh Image publish path + validator
  router-topology.md         canonical rmw_zenoh router decision + evidence
  ros2-image-validation-report.md  a captured, honest ROS2 image GREEN/RED run
  imx708-live-frames.md      live IMX708 frames over rmw_zenoh + captured GREEN proof
  imx708-live-frames-report.md  a captured, honest live-frame GREEN run
```

## Groups

Hosts are grouped several ways so plays can target the right slice:

| axis            | groups                                                            |
| --------------- | ---------------------------------------------------------------- |
| by role         | `routers`, `switches`, `masters`, `dev`, `network_devices`       |
| by class        | `special`, `edge`                                                |
| by kind         | `raspberry_pi`, `esp32_camera`                                   |
| logical sensor  | `imx708`, `thermal`, `xiao_eyes`, `esp32_eth`                    |
| criticality     | `required` vs `optional`                                         |
| reach mechanism | `ssh_hosts` (have a shell) vs `probe_hosts` (ICMP/port only)     |

Every host also lives in `pgwaam_all`, which carries the full per-host vars
(`ansible_host`, `ansible_user`, `sensors`, `services`, `heartbeat_key`,
`reachability_tcp_ports`, …) so nothing from the TOML is lost.

```bash
ansible-inventory --graph        # see the tree
ansible-inventory --host soma    # see one host's vars (services, etc.)
```

## Reachability check (RED/GREEN validation 1)

Devices are heterogeneous, so reachability is layered — the right probe per
device class:

- **Every host** → ICMP echo **and** a TCP probe of its `reachability_tcp_ports`
  (`:22` for SSH hosts, `:81` MJPEG for ESP32 cams, stream ports for headless
  Pis). Runs from the control node (`connection: local`), so it works even when
  SSH is impossible. A host is **GREEN** if ICMP answers **or** any declared
  port is open.
- **`ssh_hosts`** → `ansible.builtin.ping` (real SSH + Python round-trip) for the
  hosts with a shell; `raw` echo for the network appliances (EdgeOS may lack
  Python). ESP32 cams have no shell and are deliberately probe-only.

```bash
make reachability                 # full sweep + GREEN/RED report
make reachability ARGS="--limit required"
scripts/check_reachability.sh --gate   # exit non-zero if a REQUIRED host is RED
```

The sweep **never aborts** on an unreachable host — the report is the
deliverable. Off the shop LAN every host is RED, and that is reported honestly,
not faked. Opt into a CI gate with `--gate` (`-e fail_on_required=true`), which
fails only when a device in the `required` group is unreachable.

See [`docs/reachability-report.md`](docs/reachability-report.md) for a captured
live run (14/19 GREEN, **0 required RED** — the 5 RED hosts are optional ESP32
cameras that were powered down).

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/ansible --version            # ansible-core >= 2.16
```

## Credentials

SSH key auth is assumed for the masters and ssh-enabled Pis. The EdgeRouter /
EdgeSwitch `ubnt` credentials live in `pass` (`credential_ref` host var, e.g.
`lan/edgerouter/ubnt`) and are **not** stored in this repo. Supply them at run
time via `--ask-pass` or an `ansible_password` from a vault when you need full
SSH access to the appliances; TCP/ICMP reachability needs no credentials.
