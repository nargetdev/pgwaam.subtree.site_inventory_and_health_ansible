# DSLR daemon provisioning (rpi_zenoh_ros2_daemon)

Deploy the `rpi_zenoh_ros2_daemon` **pi_runtime** onto the shop's Raspberry Pis
and prove the MQTT heartbeat end-to-end. This is RED/GREEN validation **(2)**
(sensor/runtime liveness) building on the inventory + reachability work.

- role: [`roles/zenoh_daemon`](../roles/zenoh_daemon)
- deploy: [`playbooks/deploy_daemon.yml`](../playbooks/deploy_daemon.yml)
- validate: [`playbooks/validate_heartbeat.yml`](../playbooks/validate_heartbeat.yml)
  + [`scripts/validate_heartbeat.py`](../scripts/validate_heartbeat.py)
- captured run: [`docs/heartbeat-validation-report.md`](heartbeat-validation-report.md)

## Targets

The `raspberry_pi` group, after the inventory corrections:

| host    | reached as              | backend  | capture service             |
| ------- | ----------------------- | -------- | --------------------------- |
| id1-cm5 | `id1-cm5` (.97)         | mock     | `/dslr/id1-cm5/capture`     |
| id2-rpi4| `id2-rpi4` (.98)        | mock     | `/dslr/id2-rpi4/capture`    |
| pi3m50  | `pi3m50` (.51)          | gphoto2  | `/dslr/Canon_EOS_M50/capture` |
| notbroken | `notbroken@notbroken.local` (.96) | mock | `/dslr/notbroken/capture` |

`imx-99` was removed (does not exist). Only `pi3m50` has a DSLR; every other Pi
runs the built-in **mock** backend so capture requests never error — **the
heartbeat publishes with or without a camera attached.** The daemon repo at
`/Users/mswhiskers/pgwaam.subrepos/rpi_zenoh_ros2_daemon` is treated as
READ-ONLY and was not modified.

## Install method — ship source + venv pip install (chosen)

The role builds a tarball of `pi_runtime/` once on the control node (builtin
`tar`), ships it with `ansible.builtin.unarchive`, and `pip`-installs it into an
isolated venv at `/opt/pgwaam/venv`. Rationale:

- the daemon package `zenoh-dslr-pi-runtime` is **not on PyPI** and lives only on
  the control node, so we ship the tree rather than `pip install` a name;
- its deps (`eclipse-zenoh`, `Pillow`, `zenoh-ros2-sdk`, `paho-mqtt`) **are** on
  PyPI and resolve as aarch64 wheels on the Pis;
- a venv keeps the system Python clean and the install fully reproducible;
- no extra Ansible Galaxy collections are required (builtin modules only), which
  matters because this control node cannot reach Galaxy over TLS.

The daemon then runs under a systemd unit (`pgwaam-zenoh-daemon.service`,
`Restart=on-failure`, `StartLimitIntervalSec=0`), enabled at boot.

## Heartbeat topic reconciliation — `pgwaam/heartbeat/<name>` (chosen)

Two schemes existed:

- inventory: `pgwaam/heartbeat/<name>` (the established site convention — the
  ESP32 fleet already publishes here over MQTT);
- daemon default: `dslr/<camera_id>/heartbeat`.

We standardize on the **inventory** scheme so one subscriber can watch
`pgwaam/heartbeat/#` for every shop device. The config template sets it
explicitly on all three channels — `heartbeat.zenoh_key`,
`heartbeat.liveliness_key` (`<key>/alive`), and `heartbeat.mqtt.topic` — all from
the host's inventory `heartbeat_key`. The validator derives the same map from the
inventory, so validation and inventory cannot drift.

## Run it

Use `uv` for everything (see [`../CLAUDE.md`](../CLAUDE.md)) — the system
`ansible` on the control node is broken, so run via a `uv`-managed env:

```bash
uv venv .venv && uv pip install -r requirements.txt

uv run ansible-playbook playbooks/deploy_daemon.yml          # whole raspberry_pi group
uv run ansible-playbook playbooks/deploy_daemon.yml --limit pi3m50
uv run ansible-playbook playbooks/validate_heartbeat.yml     # ~20s MQTT GREEN/RED report
uv run ansible-playbook playbooks/validate_heartbeat.yml -e duration=30 -e gate=true  # fail on RED
```

**Graceful degradation:** the deploy targets `raspberry_pi` with
`ignore_unreachable: true`, so a powered-down / SSH-refused Pi is skipped and
named in the recap and the post-run summary — it never hard-fails the run for the
reachable Pis.

## Captured result

A real run against the live shop broker (`172.31.1.252:1883`) returned
**4/4 GREEN** — see [`heartbeat-validation-report.md`](heartbeat-validation-report.md).
`notbroken` (the `.96` IMX708 Pi) reports `host=notbroken` on topic
`pgwaam/heartbeat/notbroken`, exactly as configured.

## Follow-ups (no daemon-repo change made here)

- **Heartbeat is gated behind `zenoh.open()` + ROS 2 service startup.** In
  `runtime.py` the `HeartbeatBroadcaster` starts only after `zenoh.open()` and
  `ROS2ServiceServer(...)` succeed. We avoid pointing the daemon at the (down)
  zenoh router in a blocking way by **omitting `zenoh_config_path`** so the
  runtime uses a default peer-mode `zenoh.Config()`; `router_ip`/`router_port`
  (soma `172.31.1.252:7447`) are still passed to the ROS 2 capture service per
  spec. This was verified live: with the router down, the daemon still starts and
  the MQTT heartbeat flows. A more robust daemon would start the heartbeat
  thread *before* (or independently of) the ROS 2 service so liveness never
  depends on router reachability — recommended upstream change.
- **gphoto2 USB port is auto-detected.** The template omits an explicit
  `capture_backend.port`; if a Pi has multiple cameras, set it per host.
- The zenoh router (`soma:7447`) was unreachable during the *heartbeat* work, so
  the Zenoh-side heartbeat/liveliness could not be observed on the graph; the MQTT
  mirror (the validation path) is unaffected. **Update:** the router target has
  since been reconciled onto the proven-live LAN endpoint `172.31.1.252:7447`
  (see [`router-topology.md`](router-topology.md)) and the native ROS 2 Image
  publish path is now wired into this role + validated — see
  [`ros2-image-path.md`](ros2-image-path.md).
