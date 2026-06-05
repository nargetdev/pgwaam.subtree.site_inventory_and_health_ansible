# Native ROS 2 Image path (rmw_zenoh) + validation

Wire the daemon's native `rmw_zenoh` `sensor_msgs/msg/Image` publish path into
provisioning, and validate it from the control node. This is the ROS 2 half of
RED/GREEN validation **(2)** ("verify sensor liveness through ROS 2 or other
means") in [`AGENTS_BACKLOG/ansible_inventory-feat.md`](../AGENTS_BACKLOG/ansible_inventory-feat.md).
Builds on the DSLR daemon provisioning + MQTT heartbeat work
([`daemon-provisioning.md`](daemon-provisioning.md)).

- role block: [`roles/zenoh_daemon`](../roles/zenoh_daemon) (`config.json.j2` →
  `ros2_publish`, `defaults/main.yml`, `tasks/main.yml` derives `zd_camera_capable`)
- group override: [`inventory/group_vars/raspberry_pi.yml`](../inventory/group_vars/raspberry_pi.yml)
- validate: [`playbooks/validate_ros2_image.yml`](../playbooks/validate_ros2_image.yml)
  + [`scripts/validate_ros2_image.py`](../scripts/validate_ros2_image.py)
- captured run: [`ros2-image-validation-report.md`](ros2-image-validation-report.md)
- router decision: [`router-topology.md`](router-topology.md)

## The shared contract

The daemon's `pi_runtime` is separately gaining a `ros2_publish` config block + a
native downsampled-`rgb8` Image publisher. The **ansible side renders that block**
into each camera-capable Pi's config, so the two must agree EXACTLY:

```json
"ros2_publish": {
  "enabled": true,
  "topic": "/dslr/<camera_id>/image_raw",
  "encoding": "rgb8",
  "max_width": 640,
  "max_height": 480,
  "domain_id": 0,
  "router_ip": "172.31.1.252",
  "router_port": 7447,
  "qos_reliability": "reliable",
  "qos_history_depth": 5
}
```

`router_ip` / `router_port` / `domain_id` / `max_width` / `max_height` are
overridable via `roles/zenoh_daemon/defaults/main.yml` and
`inventory/group_vars/raspberry_pi.yml`; the defaults are the values above.
`router_ip`/`router_port` default to the reconciled canonical router
(`zd_router_ip`/`zd_router_port`) — see [`router-topology.md`](router-topology.md).

### `camera_id` derivation (matches the role and the live graph)

The template gates the block on `zd_ros2_publish_enabled and zd_camera_capable`
(a Pi carrying a `dslr_gphoto2` or `imx708_stream` sensor), and reuses the role's
existing `camera_id`:

| host | sensor | `camera_id` | rendered topic |
| --- | --- | --- | --- |
| pi3m50 | Canon EOS M50 (DSLR) | `Canon_EOS_M50` | `/dslr/Canon_EOS_M50/image_raw` |
| id1-cm5 | IMX708 | `id1-cm5` | `/dslr/id1-cm5/image_raw` |
| id2-rpi4 | IMX708 | `id2-rpi4` | `/dslr/id2-rpi4/image_raw` |
| notbroken | IMX708 | `notbroken` | `/dslr/notbroken/image_raw` |

This matches the live `dslr/<id>/capture` services on the router, so the publish
topic and the capture service share one identity.

## The validator

`scripts/validate_ros2_image.py` reuses the colorbars-spike approach
(`spikes/colorbars_cdr_publisher.py` in the daemon repo). It needs **no ROS 2
install** — only `zenoh` + `rosbags`, both already in the daemon venv:

1. a **plain** Zenoh client connects to the router (`client` mode, multicast off);
2. for each camera-capable Pi it subscribes to the rmw_zenoh data key
   `<domain>/dslr/<camera_id>/image_raw/**` (type + RIHS01 hash wildcarded);
3. each payload is **`rosbags`-CDR-decoded** as `sensor_msgs/msg/Image`, asserting
   `encoding == rgb8` and non-empty `data`;
4. it also queries rmw_zenoh **liveliness** for a publisher (`/MP/`) of the
   topic's Image type, so a *declared but quiet* publisher is reported honestly.

```bash
ansible-playbook playbooks/validate_ros2_image.yml                 # require=frames (strict)
ansible-playbook playbooks/validate_ros2_image.yml -e require=discovery
ansible-playbook playbooks/validate_ros2_image.yml -e duration=30 -e gate=true
make validate-ros2-image
```

### Honesty: frames only flow on a capture trigger

Real DSLR Image frames are published on the `/dslr/<id>/image_raw` topic only
when a capture is triggered (the `dslr/<id>/capture` `SetBool` service). So a
quiet window is **not** proof of failure. Two gate levels make this explicit:

- `--require frames` (default): GREEN only if a real `rgb8` Image decoded.
- `--require discovery`: GREEN if a frame decoded **or** the topic's publisher is
  at least declared on the router (liveliness present).

The validator deliberately does **not** auto-fire the physical Canon shutter; the
capture-trigger path is left to an explicit, authorized step. Liveliness gives a
non-destructive liveness signal in the meantime.

## Captured results (real, 2026-06-04, router `172.31.1.252:7447`)

### 1. End-to-end decode PROVEN against a live Image on the contract keyexpr

The `/spike/colorbars` publisher from the original spike had stopped, so to prove
the full path on the exact contract topic shape a synthetic `rgb8` publisher was
run via `zenoh_ros2_sdk` on `/dslr/spike_cam/image_raw` (640×480, the contract
dims) and the validator read it back:

```
GREEN spike_cam  /dslr/spike_cam/image_raw  frames=19  disc=Y \
      [640x480 rgb8 step=1920 bytes=921600] fresh rgb8 Image decoded
GREEN: 1/1 camera-capable Pis (require=frames)
```

→ plain-zenoh subscribe + `rosbags` CDR decode of a real rmw_zenoh
`sensor_msgs/Image` at the exact contract dimensions: **works**.

### 2. The real inventory Pis (honest GREEN/RED)

`ansible-playbook playbooks/validate_ros2_image.yml` — the map is built straight
from the inventory:

```
--require frames (strict):
RED   id1-cm5    /dslr/id1-cm5/image_raw         frames=0  disc=n  no frames, no publisher discovered
RED   id2-rpi4   /dslr/id2-rpi4/image_raw        frames=0  disc=n  no frames, no publisher discovered
RED   notbroken  /dslr/notbroken/image_raw       frames=0  disc=n  no frames, no publisher discovered
RED   pi3m50     /dslr/Canon_EOS_M50/image_raw   frames=0  disc=Y  publisher discovered (liveliness), no frames — capture trigger may be required
GREEN: 0/4 camera-capable Pis (require=frames)

--require discovery:
GREEN pi3m50     /dslr/Canon_EOS_M50/image_raw   frames=0  disc=Y  publisher discovered (liveliness)
GREEN: 1/4 camera-capable Pis (require=discovery)
```

Honest reading:

- **pi3m50 → `/dslr/Canon_EOS_M50/image_raw`** is **discovered** — a live
  `zenoh_dslr_gateway_m50` node declares an Image **publisher** for this exact
  topic on the router (verified token: `…/MP/…/zenoh_dslr_gateway_m50/%dslr%Canon_EOS_M50%image_raw/sensor_msgs::msg::dds_::Image_/RIHS01_d31d41a9…`).
  No frames flowed in the window because no capture was triggered. GREEN under
  `--require discovery`, RED under the strict `--require frames` — both correct.
- **id1-cm5 / id2-rpi4 / notbroken** have no `/dslr/<id>/image_raw` publisher on
  the router yet (the daemon's native publisher is not deployed to them). RED —
  honestly.

The auto-generated per-run artifact is
[`ros2-image-validation-report.md`](ros2-image-validation-report.md) (strict
`--require frames`).

## Status / follow-ups

- The role now renders the `ros2_publish` block; deploy with
  `ansible-playbook playbooks/deploy_daemon.yml` once the daemon's pi_runtime
  ships its matching `ros2_publish` consumer + native publisher.
- Once deployed, re-run `make validate-ros2-image`; pi3m50 should go GREEN under
  `--require frames` after a capture, and the IMX708 Pis should be discovered.
- A future, authorized step can add a `--trigger` capture (call the
  `dslr/<id>/capture` `SetBool` service) to make the strict run self-sufficient.
