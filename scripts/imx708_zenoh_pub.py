#!/usr/bin/env python3
"""feat::imx708-zenoh-pub-LIVE_FRAMES — publish LIVE IMX708 frames over rmw_zenoh.

Captures real frames from a Raspberry Pi IMX708 camera and publishes them as
NATIVE rmw_zenoh ``sensor_msgs/msg/Image`` — **raw ``rgb8``, never JPEG/compressed**
— onto the shop router so the ROS 2 graph + Foxglove bridge can read them and
``scripts/validate_ros2_image.py`` can score them GREEN with real frames.

Runs ON the Pi (e.g. id1-cm5). It needs BOTH the system ``picamera2`` (for the
camera) and the daemon venv's ``zenoh_ros2_sdk`` + ``rosbags`` (for the rmw_zenoh
CDR publish). Those live in different Python environments, so run the daemon venv
interpreter with the system dist-packages on PYTHONPATH:

    PYTHONPATH=/usr/lib/python3/dist-packages \
      /opt/pgwaam/venv/bin/python scripts/imx708_zenoh_pub.py \
        --camera 0 --topic /ns_cam_id1/image_raw \
        --width 320 --height 240 --rate 5 --duration 60 \
        --router-ip 172.31.1.252 --router-port 7447 --domain-id 0

Downsampling is deliberate (``--width/--height``) to keep the validation cheap —
a 320x240 rgb8 frame is ~230 KB vs ~36 MB for a full 4608x2592 sensor read.
"""
from __future__ import annotations

import argparse
import sys
import time

import numpy as np


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=0, help="picamera2 camera index")
    ap.add_argument("--topic", default="/ns_cam_id1/image_raw",
                    help="ROS 2 topic (image_raw carries raw Image, not compressed)")
    ap.add_argument("--frame-id", default="ns_cam_id1", help="Image header frame_id")
    ap.add_argument("--width", type=int, default=320, help="downsampled width")
    ap.add_argument("--height", type=int, default=240, help="downsampled height")
    ap.add_argument("--rate", type=float, default=5.0, help="publish rate (Hz)")
    ap.add_argument("--duration", type=float, default=60.0,
                    help="seconds to run (<=0 = forever)")
    ap.add_argument("--router-ip", default="172.31.1.252")
    ap.add_argument("--router-port", type=int, default=7447)
    ap.add_argument("--domain-id", type=int, default=0)
    ap.add_argument("--warmup", type=float, default=1.0,
                    help="seconds to let AE/AWB settle before publishing")
    return ap.parse_args()


def main() -> int:
    args = parse_args()

    # Imports here so --help works without the camera/zenoh stack present.
    from picamera2 import Picamera2
    from zenoh_ros2_sdk import ROS2Publisher, get_message_class

    picam = Picamera2(args.camera)
    # RGB888 main stream at the downsampled size. NOTE picamera2's "RGB888"
    # delivers channels in B,G,R memory order, so we reverse to true R,G,B for
    # the sensor_msgs encoding "rgb8".
    cfg = picam.create_video_configuration(
        main={"size": (args.width, args.height), "format": "RGB888"})
    picam.configure(cfg)
    picam.start()
    if args.warmup > 0:
        time.sleep(args.warmup)

    pub = ROS2Publisher(
        topic=args.topic, msg_type="sensor_msgs/msg/Image",
        domain_id=args.domain_id, router_ip=args.router_ip, router_port=args.router_port)
    print(f"[imx708] camera={args.camera} -> topic {args.topic}", flush=True)
    print(f"[imx708] keyexpr   = {pub.keyexpr}", flush=True)
    print(f"[imx708] dds_type  = {pub.dds_type_name}", flush=True)
    print(f"[imx708] type_hash = {pub.type_hash}", flush=True)

    Header = get_message_class("std_msgs/msg/Header")
    Time = get_message_class("builtin_interfaces/msg/Time")

    period = 1.0 / args.rate if args.rate > 0 else 0.2
    deadline = None if args.duration <= 0 else time.time() + args.duration
    n = 0
    try:
        while deadline is None or time.time() < deadline:
            arr = picam.capture_array("main")          # (H, W, 3) uint8, B,G,R order
            rgb = np.ascontiguousarray(arr[:, :, ::-1])  # -> R,G,B for rgb8
            h, w = rgb.shape[:2]
            now = time.time()
            pub.publish(
                header=Header(
                    stamp=Time(sec=int(now), nanosec=int((now % 1) * 1e9)),
                    frame_id=args.frame_id),
                height=h, width=w, encoding="rgb8", is_bigendian=0,
                step=w * 3, data=rgb.reshape(-1))
            n += 1
            if n % 10 == 1:
                px = rgb.reshape(-1, 3).mean(axis=0)
                print(f"[imx708] frame #{n} {w}x{h} rgb8 "
                      f"mean(rgb)=({px[0]:.0f},{px[1]:.0f},{px[2]:.0f}) "
                      f"seq~{pub.sequence_number}", flush=True)
            time.sleep(period)
    except KeyboardInterrupt:
        print("[imx708] interrupted", flush=True)
    finally:
        print(f"[imx708] total frames published: {n}", flush=True)
        pub.close()
        picam.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
