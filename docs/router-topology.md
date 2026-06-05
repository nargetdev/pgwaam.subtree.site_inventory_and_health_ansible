# rmw_zenoh router topology — canonical target reconciliation

The shop's native ROS 2 stack runs over **rmw_zenoh**: ROS 2 nodes (cameras,
the DSLR gateways, Foxglove bridge) speak to each other through a Zenoh router
rather than DDS multicast. Everything that publishes a ROS 2 topic — and every
validator that wants to read one — must point at the **same** router.

## Decision

> **The canonical rmw_zenoh router for `photogrammetricwaam-shop` is
> `soma` on the LAN: `tcp/172.31.1.252:7447`.**

This is set everywhere in this repo:

- `roles/zenoh_daemon/defaults/main.yml` → `zd_router_ip` / `zd_router_port`
  (passed to the daemon's ROS 2 capture service), and the native Image publish
  block `zd_ros2_router_ip` / `zd_ros2_router_port` (which default to the same).
- `inventory/group_vars/raspberry_pi.yml` → `zd_ros2_router_ip` /
  `zd_ros2_router_port` (the site-level override knob).
- `playbooks/validate_ros2_image.yml` → `router_ip` / `router_port`.
- `soma`'s inventory entry already advertises the `zenoh_router` service on
  port `7447` (`inventory/hosts.yml`).

## Why this one — the configs disagreed

Two router targets were in circulation before this change:

| candidate | address | problem |
| --- | --- | --- |
| Tailscale | `tcp/100.97.33.27:17447` | overlay-only; not reachable from the shop LAN, and the daemon spike found a stray `ZENOH_CONFIG_OVERRIDE` silently hijacking connections to it |
| **LAN (chosen)** | `tcp/172.31.1.252:7447` | soma on the shop subnet `172.31.1.0/24`; reachable by every Pi and the control node; this is where the live ROS 2 graph actually is |

## Evidence the LAN target is the live one

Captured on **2026-06-04** from the control node (macbook, `172.31.1.102`, on the
shop LAN), a *plain* Zenoh client connected to `tcp/172.31.1.252:7447` and saw the
live ROS 2 graph:

- **`/spike/colorbars`** — the proven native `sensor_msgs/msg/Image` from the
  `zenoh_ros2_sdk` spike (RIHS01 `d31d41a9…`), the same topic that **Foxglove
  bridge on soma `:8765` displays live** (the colorbars were confirmed visible in
  Foxglove via this `:7447` router — the original proof this path works).
- **`zenoh_dslr_gateway_m50`** declaring an Image **publisher** (`/MP/`) on
  `%dslr%Canon_EOS_M50%image_raw` (`sensor_msgs::msg::dds_::Image_`), plus a
  `zenoh_dslr_gateway_6d` doing the same for the Canon EOS 6D.
- **`dslr/<id>/capture`** `std_srvs/SetBool` services for `Canon_EOS_M50`,
  `id2-rpi4`, `notbroken`, `Canon_EOS_6D` — matching the role's `camera_id`
  derivation.
- IMX708 `cam0/cam2 camera_info` + `cam0/cam4 image_raw` publishers and the
  per-Pi `pi/<name>/...` telemetry.

Port reachability the same day (`nc -z 172.31.1.252`): `7447` (zenoh), `1883`
(MQTT), `8765` (Foxglove) all **open**.

The Tailscale endpoint, by contrast, is not on the LAN and could not be used by
the LAN-attached Pis or the control node.

## How to re-verify

```bash
nc -z 172.31.1.252 7447 && echo "router reachable"
# decode a live ROS2 Image off this router (needs zenoh + rosbags — pulled in via uv):
uv run --with zenoh --with rosbags python scripts/validate_ros2_image.py \
    --expect '_probe=/spike/colorbars' \
    --router-ip 172.31.1.252 --router-port 7447 --duration 8 --require frames
```

See [`ros2-image-path.md`](ros2-image-path.md) for the full native-Image publish
path and its validator.
