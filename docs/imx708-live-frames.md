# IMX708 live frames over rmw_zenoh (`feat::imx708-zenoh-pub-LIVE_FRAMES`)

Push **real, live IMX708 camera frames** onto the shop's rmw_zenoh router as
native `sensor_msgs/msg/Image` — **raw `rgb8`, never JPEG/compressed** — so the
ROS 2 graph + Foxglove bridge display them and
[`validate_ros2_image.py`](../scripts/validate_ros2_image.py) scores them GREEN
with *actual frames* (not just liveliness). This makes RED/GREEN validation **(2)**
GREEN-for-real on a camera Pi, complementing the `ros2_publish` provisioning in
[`ros2-image-path.md`](ros2-image-path.md).

- publisher: [`scripts/imx708_zenoh_pub.py`](../scripts/imx708_zenoh_pub.py)
- run it: [`playbooks/run_imx708_pub.yml`](../playbooks/run_imx708_pub.yml)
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

The playbook ships the script to `/opt/pgwaam/` and launches it detached:

```bash
ansible-playbook playbooks/run_imx708_pub.yml                 # id1-cm5, 320x240@5Hz, 120s
ansible-playbook playbooks/run_imx708_pub.yml -e duration=0   # run forever
ansible-playbook playbooks/run_imx708_pub.yml -e camera=1 -e pub_topic=/ns_cam_id1b/image_raw
```

> **Topic name:** `/ns_cam_id1/image_raw` is the explicitly requested target and is
> the default. The generated inventory models id1-cm5's cameras as `/cam2` and
> `/cam3`; override `-e pub_topic=/cam2/image_raw -e frame_id=cam2` to match that
> convention instead. `image_raw` carries the **raw** `Image` (a sibling
> `image_raw/compressed` would carry JPEG — deliberately not used here).

## Captured result — LIVE, GREEN with real frames (2026-06-04)

Publisher on `id1-cm5` (IMX708 camera 0), validated from the control node
(macbook, on the LAN) with a plain-zenoh + `rosbags` CDR subscriber:

**Pi side** (`scripts/imx708_zenoh_pub.py`):
```
[imx708] camera=0 -> topic /ns_cam_id1/image_raw
[imx708] keyexpr   = 0/ns_cam_id1/image_raw/sensor_msgs::msg::dds_::Image_/RIHS01_d31d41a9…
[imx708] frame #1   320x240 rgb8 mean(rgb)=(99,92,90) seq~1
[imx708] frame #301 320x240 rgb8 mean(rgb)=(98,91,89) seq~301
```
The per-frame `mean(rgb)` drifts frame-to-frame (98→96 / 89→87 / 88→89) — real
sensor noise + auto-exposure, i.e. genuinely **live**, not a static test pattern.

**Control node** (`scripts/validate_ros2_image.py`, strict `--require frames`):
```
GREEN id1-cm5  /ns_cam_id1/image_raw  frames=59  disc=Y \
      [320x240 rgb8 step=960 bytes=230400] fresh rgb8 Image decoded
GREEN: 1/1 camera-capable Pis (require=frames)
```

`bytes=230400` = 320·240·3, i.e. a full raw rgb8 frame round-tripped over
rmw_zenoh and CDR-decoded. Auto-generated artifact:
[`imx708-live-frames-report.md`](imx708-live-frames-report.md).

## Notes / follow-ups

- **Not persistent.** The publisher runs for `--duration` then exits (default
  120 s). To run it as a managed service, wrap it in a systemd unit like
  `roles/zenoh_daemon`'s (`Restart=on-failure`); left out here to keep the change
  focused on *getting live frames flowing + validated*.
- **Channel order** assumes picamera2 `RGB888` is B,G,R in memory (documented
  behaviour) and reverses it. If Foxglove shows swapped colours, drop the
  `[:, :, ::-1]` reverse in `imx708_zenoh_pub.py`.
- The second IMX708 (`--camera 1`) and the Lepton are available for additional
  topics; only camera 0 → `/ns_cam_id1/image_raw` was exercised here.
- Camera access is exclusive — stop a running publisher (`pkill -f
  imx708_zenoh_pub`) before starting another on the same camera.
