# IMX708 live frames over rmw_zenoh (`feat::imx708-zenoh-pub-LIVE_FRAMES`)

Push **real, live IMX708 camera frames** onto the shop's rmw_zenoh router as
native `sensor_msgs/msg/Image` — **raw `rgb8`, never JPEG/compressed** — so the
ROS 2 graph + Foxglove bridge display them and
[`validate_ros2_image.py`](../scripts/validate_ros2_image.py) scores them GREEN
with *actual frames* (not just liveliness). This makes RED/GREEN validation **(2)**
GREEN-for-real on a camera Pi, complementing the `ros2_publish` provisioning in
[`ros2-image-path.md`](ros2-image-path.md).

- publisher: [`scripts/imx708_zenoh_pub.py`](../scripts/imx708_zenoh_pub.py)
- persistent provisioning (systemd + tmux monitor): [`roles/imx708_publisher`](../roles/imx708_publisher)
  via [`playbooks/provision_imx708_pub.yml`](../playbooks/provision_imx708_pub.yml)
- ad-hoc run (tmux, bounded): [`playbooks/run_imx708_pub.yml`](../playbooks/run_imx708_pub.yml)
- captured run: [`imx708-live-frames-report.md`](imx708-live-frames-report.md)
- router decision: [`router-topology.md`](router-topology.md)

## How it works

`id1-cm5` carries two IMX708 cameras (`rpicam-hello --list-cameras`: indices 0/1,
4608×2592 RGGB) plus a PureThermal (Lepton). The publisher:

1. captures a **downsampled** RGB frame with the system **`picamera2`**
   (default 320×240 — ~230 KB vs ~36 MB for a full sensor read; "easy on
   validation" by design);
2. converts picamera2's `RGB888` (which is B,G,R in memory) to true R,G,B;
3. publishes it as `sensor_msgs/msg/Image` (`encoding=rgb8`, `step=width*3`,
   `data` = raw uint8) via **`zenoh_ros2_sdk`** straight onto the router
   (`172.31.1.252:7447`, domain 0) — no JPEG, no `image_transport`, no ROS 2
   install needed.

`picamera2` lives in the **system** Python; `zenoh_ros2_sdk` + `rosbags` live in
the **daemon venv** (`/opt/pgwaam/venv`, deployed by `roles/zenoh_daemon`). They
are different environments, so the publisher runs the venv interpreter with the
system `dist-packages` on `PYTHONPATH`:

```bash
PYTHONPATH=/usr/lib/python3/dist-packages \
  /opt/pgwaam/venv/bin/python /opt/pgwaam/imx708_zenoh_pub.py \
    --camera 0 --topic /ns_cam_id1/image_raw --width 320 --height 240 \
    --rate 5 --duration 120 --router-ip 172.31.1.252 --router-port 7447
```

> **Topic name:** `/ns_cam_<host>/image_raw` (sanitized hostname) is the default;
> `id1-cm5` keeps `/ns_cam_id1/image_raw` via its host_vars. The generated
> inventory models id1-cm5's cameras as `/cam2`/`/cam3` — override `imxp_topic` to
> match if desired. `image_raw` carries the **raw** `Image` (a sibling
> `image_raw/compressed` would carry JPEG — deliberately not used here).

## Two ways to run it

**Persistent (systemd) — provisioning, survives reboot.** `roles/imx708_publisher`
installs the script, an env-bridging launcher, a per-camera `EnvironmentFile`, a
templated `pgwaam-imx708-pub@<cam>.service` (`Restart=on-failure`, enabled at
boot), and a read-only tmux monitor unit `pgwaam-imx708-logs.service` that keeps a
`ZENOH_DAEMON__LOGS` session tailing the log. Per-host settings (topic, which
conflicting camera service to free) live in `inventory/host_vars/<host>.yml`.

```bash
ansible-playbook playbooks/provision_imx708_pub.yml                  # imx708 group
ansible-playbook playbooks/provision_imx708_pub.yml -e imx_hosts=id1-cm5
make validate-ros2-image    # or scripts/validate_ros2_image.py per topic
```

Watch / manage on a Pi:
```bash
ssh <user>@<host> 'tmux attach -t ZENOH_DAEMON__LOGS'   # Ctrl-b d to detach
ssh <user>@<host> 'systemctl status pgwaam-imx708-pub@0'
```

**Ad-hoc (tmux, bounded) — quick demo.** `run_imx708_pub.yml` ships the script and
launches it in a watchable `imx708-pub` tmux session for `--duration` seconds:

```bash
ansible-playbook playbooks/run_imx708_pub.yml -e imx_hosts=notbroken -e duration=120
```

Both playbooks **precheck the camera** and honestly skip a Pi with none attached.

### Freeing a busy camera (the cameras already have owners)

A camera is exclusive, and both shop camera Pis ship with their own camera owner:
- **id1-cm5**: `picamera2-streamer@0/@1` (systemd HTTP **MJPEG/JPEG** on :8000/:8001).
- **notbroken**: `pgwaam-imx708@0/@1` (plain-zenoh `imx708/<id>/frames`+`/monitor`,
  **not** rmw_zenoh `image_raw`).

The role **stops + disables** the conflicting unit named in host_vars (so it does
not fight for the sensor at boot) before starting the raw publisher. This is
reversible — restore the original owner with:

```bash
ssh id1-cm5@id1-cm5    'sudo systemctl enable --now picamera2-streamer@0'
ssh notbroken@notbroken.local 'sudo systemctl enable --now pgwaam-imx708@0 pgwaam-imx708@1'
```

## Fleet status (provisioned 2026-06-05, router `172.31.1.252:7447`)

| Pi | camera | result |
| --- | --- | --- |
| **id1-cm5** | IMX708 cam 0 | 🟢 GREEN — `pgwaam-imx708-pub@0` (systemd) → `/ns_cam_id1/image_raw`; freed `picamera2-streamer@0` |
| **notbroken** | IMX708 cam 0 | 🟢 GREEN — `pgwaam-imx708-pub@0` (systemd) → `/ns_cam_notbroken/image_raw`; freed `pgwaam-imx708@0/@1` |
| **id2-rpi4** | none | ⚪ skipped — `rpicam-hello`: *"No cameras available!"* (no camera attached) |

Control-node validation (`scripts/validate_ros2_image.py`, strict `--require frames`):
```
GREEN id1-cm5    /ns_cam_id1/image_raw        frames=50 disc=Y [320x240 rgb8 step=960 bytes=230400]
GREEN notbroken  /ns_cam_notbroken/image_raw  frames=50 disc=Y [320x240 rgb8 step=960 bytes=230400]
GREEN: 2/2 camera-capable Pis (require=frames)
```
`bytes=230400` = 320·240·3 — a full raw rgb8 frame round-tripped over rmw_zenoh and
CDR-decoded. Per-frame `mean(rgb)` drifts frame-to-frame (real AE/noise), i.e.
genuinely **live**. Both `pgwaam-imx708-pub@0` and `pgwaam-imx708-logs` are
`systemctl is-enabled` = **enabled** on both Pis, and the freed camera services are
**disabled**. Auto-generated artifact:
[`imx708-live-frames-report.md`](imx708-live-frames-report.md).

## Notes / follow-ups

- **Persistence:** units are `enabled` at boot (verified via `systemctl is-enabled`);
  not yet reboot-tested in this session. The log grows unbounded (`append:`) — add
  logrotate if it runs long-term.
- **Channel order** assumes picamera2 `RGB888` is B,G,R in memory (documented
  behaviour) and reverses it. If Foxglove shows swapped colours, drop the
  `[:, :, ::-1]` reverse in `imx708_zenoh_pub.py`.
- The second IMX708 (`--camera 1`) and the Lepton are free for additional topics;
  only camera 0 was provisioned per host. Add a `pgwaam-imx708-pub@1` instance
  (own env file + topic) to stream the second camera.
- id2-rpi4 is in the `imx708` inventory group but has no camera attached — it needs
  hardware before it can stream.
