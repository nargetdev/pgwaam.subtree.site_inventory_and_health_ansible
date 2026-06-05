#!/usr/bin/env python3
"""Validate the native rmw_zenoh ROS 2 Image path per camera-capable Pi.

Reuses the colorbars-spike verifier approach (spikes/colorbars_cdr_publisher.py
in the daemon repo): a PLAIN zenoh client connects to the shop router, subscribes
to the rmw_zenoh DATA key expression for each Pi's image topic

    <domain_id>/dslr/<camera_id>/image_raw/**

and ``rosbags``-CDR-decodes whatever arrives, asserting a fresh ``rgb8``
``sensor_msgs/msg/Image`` with non-empty data. No ROS 2 install is required on
the control node — only ``zenoh`` + ``rosbags`` (both ship in the daemon venv).

Honesty model — real Image frames only flow on a capture trigger, so a quiet
window does NOT necessarily mean the path is broken. The validator therefore
also queries rmw_zenoh **liveliness** tokens to see whether a publisher for the
topic is *declared* on the router, and reports three signals per Pi:

    frames      decoded rgb8 Image samples received during the window
    discovered  a publisher liveliness token for <topic>/Image exists
    verdict     GREEN / RED per --require (frames | discovery)

  --require frames     (default) GREEN only if a real frame decoded
  --require discovery  GREEN if a frame decoded OR a publisher is discovered
                       (honest "topic is live / liveliness present" check when
                       no capture has been triggered)

Usage:
    validate_ros2_image.py \
        --expect-json '{"pi3m50":"/dslr/Canon_EOS_M50/image_raw"}' \
        [--router-ip 172.31.1.252] [--router-port 7447] [--domain-id 0] \
        [--duration 15] [--require frames|discovery] [--report PATH] [--gate]

    # prove the decoder against any live Image topic (e.g. the colorbars spike):
    validate_ros2_image.py --expect '_selftest=/spike/colorbars' --require frames
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from collections import defaultdict


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--router-ip", default="172.31.1.252")
    ap.add_argument("--router-port", type=int, default=7447)
    ap.add_argument("--domain-id", type=int, default=0)
    ap.add_argument("--duration", type=int, default=15, help="subscribe window (s)")
    ap.add_argument("--encoding", default="rgb8", help="expected Image encoding")
    ap.add_argument(
        "--expect-json", default="{}",
        help='JSON object mapping pi name -> ROS topic (/dslr/<cam>/image_raw)',
    )
    ap.add_argument(
        "--expect", action="append", default=[],
        help="name=topic (repeatable); merged with --expect-json",
    )
    ap.add_argument(
        "--require", choices=["frames", "discovery"], default="frames",
        help="GREEN gate: 'frames' needs a decoded Image; "
             "'discovery' also accepts a discovered publisher (liveliness)",
    )
    ap.add_argument("--report", help="write a Markdown report to this path")
    ap.add_argument("--gate", action="store_true",
                    help="exit non-zero if any expected Pi is RED")
    return ap.parse_args()


def build_expect(args) -> dict[str, str]:
    expect: dict[str, str] = {}
    try:
        expect.update(json.loads(args.expect_json))
    except json.JSONDecodeError as exc:
        print(f"error: --expect-json is not valid JSON: {exc}", file=sys.stderr)
        raise SystemExit(2)
    for pair in args.expect:
        name, _, topic = pair.partition("=")
        if name and topic:
            expect[name] = topic
    return expect


def data_keyexpr(domain_id: int, topic: str) -> str:
    """rmw_zenoh data-plane key for a topic, wildcarding type+hash.

    Mirrors zenoh_ros2_sdk.keyexpr.topic_keyexpr:
        <domain_id>/<fully_qualified_name>/<type>/<type_hash>
    We don't know the publisher's exact RIHS01 hash, so end with '**'.
    """
    return f"{domain_id}/{topic.lstrip('/')}/**"


def liveliness_pattern(domain_id: int) -> str:
    return f"@ros2_lv/{domain_id}/**"


def mangled_topic(topic: str) -> str:
    """rmw_zenoh mangles a topic '/a/b' into the token as '%a%b'."""
    return "%" + topic.lstrip("/").replace("/", "%")


def main() -> int:
    args = parse_args()
    expect = build_expect(args)
    if not expect:
        print("error: no expected Pis given (--expect-json / --expect)",
              file=sys.stderr)
        return 2

    # The daemon-repo spike found that a stray ZENOH_CONFIG_OVERRIDE on the
    # control host silently hijacks the connection. Drop it so we connect to the
    # router we were actually told to use.
    for var in ("ZENOH_CONFIG_OVERRIDE", "ZENOH_SESSION_CONFIG_URI"):
        if os.environ.pop(var, None) is not None:
            print(f"# note: unset {var} (would override the router target)")

    import zenoh
    from rosbags.typesys import Stores, get_typestore

    typestore = get_typestore(Stores.ROS2_HUMBLE)  # CDR layout is distro-stable

    cfg = zenoh.Config()
    cfg.insert_json5("mode", json.dumps("client"))
    cfg.insert_json5(
        "connect/endpoints",
        json.dumps([f"tcp/{args.router_ip}:{args.router_port}"]),
    )
    cfg.insert_json5("scouting/multicast/enabled", json.dumps(False))

    # per-topic accumulators
    frames: dict[str, list[dict]] = defaultdict(list)
    errors: dict[str, list[str]] = defaultdict(list)
    lock = threading.Lock()

    def make_cb(name: str):
        def _cb(sample):
            try:
                payload = sample.payload
                raw = payload.to_bytes() if hasattr(payload, "to_bytes") else bytes(payload)
                msg = typestore.deserialize_cdr(raw, "sensor_msgs/msg/Image")
                with lock:
                    frames[name].append({
                        "t": time.time(),
                        "width": int(msg.width),
                        "height": int(msg.height),
                        "encoding": str(msg.encoding),
                        "step": int(msg.step),
                        "data_len": int(len(msg.data)),
                        "key": str(sample.key_expr),
                    })
            except Exception as exc:  # decode failure is real signal — record it
                with lock:
                    errors[name].append(f"{type(exc).__name__}: {exc}")
        return _cb

    print(
        f"# plain-zenoh subscribe to tcp/{args.router_ip}:{args.router_port} "
        f"domain={args.domain_id} for {args.duration}s; decode with rosbags CDR",
        flush=True,
    )
    started = time.time()
    session = zenoh.open(cfg)
    subs = []
    try:
        for name in sorted(expect):
            ke = data_keyexpr(args.domain_id, expect[name])
            print(f"#   {name:<12} subscribe {ke}")
            subs.append(session.declare_subscriber(ke, make_cb(name)))

        # liveliness discovery (snapshot before + after the window)
        discovered = discover_publishers(session, args.domain_id, expect)

        time.sleep(args.duration)

        # refresh discovery after the window too (publishers may appear late)
        for name, ke in discover_publishers(session, args.domain_id, expect).items():
            discovered[name] = discovered.get(name) or ke
    finally:
        for s in subs:
            try:
                s.undeclare()
            except Exception:
                pass
        session.close()
    elapsed = time.time() - started

    rows = build_rows(args, expect, frames, errors, discovered, elapsed)
    print_table(args, rows, elapsed)

    if args.report:
        write_report(args, rows, elapsed)
        print(f"wrote report: {args.report}")

    green_n = sum(1 for r in rows if r["green"])
    if args.gate and green_n != len(rows):
        return 1
    return 0


def discover_publishers(session, domain_id: int, expect: dict[str, str]) -> dict[str, str]:
    """Return {name: token_key} for topics that have a publisher (MP) declared."""
    found: dict[str, str] = {}
    want = {name: mangled_topic(topic) for name, topic in expect.items()}
    try:
        for reply in session.liveliness().get(liveliness_pattern(domain_id), timeout=3.0):
            ok = getattr(reply, "ok", None)
            if ok is None:
                continue
            key = str(ok.key_expr)
            # publisher endpoint tokens carry "/MP/" and the Image dds type
            if "/MP/" not in key or "sensor_msgs::msg::dds_::Image_" not in key:
                continue
            for name, frag in want.items():
                if name not in found and f"/{frag}/" in key:
                    found[name] = key
    except Exception as exc:
        print(f"# warning: liveliness query failed: {exc}", file=sys.stderr)
    return found


def build_rows(args, expect, frames, errors, discovered, elapsed):
    rows = []
    for name in sorted(expect):
        topic = expect[name]
        got = frames.get(name, [])
        errs = errors.get(name, [])
        # a "good" frame: matches expected encoding and has data
        good = [f for f in got if f["encoding"] == args.encoding and f["data_len"] > 0]
        has_frame = len(good) >= 1
        was_discovered = name in discovered
        last = good[-1] if good else (got[-1] if got else None)

        if args.require == "frames":
            green = has_frame
        else:  # discovery
            green = has_frame or was_discovered

        if has_frame:
            note = "fresh rgb8 Image decoded"
        elif got and not good:
            enc = got[-1]["encoding"]
            note = f"{len(got)} Image(s) but encoding={enc!r} (expected {args.encoding!r})"
        elif errs:
            note = f"payload(s) arrived but decode failed: {errs[-1]}"
        elif was_discovered:
            note = "publisher discovered (liveliness) but no frames — capture trigger may be required"
        else:
            note = "no frames and no publisher discovered — daemon ros2_publish not running"

        rows.append({
            "name": name, "topic": topic, "green": green,
            "frames": len(good), "raw": len(got), "discovered": was_discovered,
            "dims": (f"{last['width']}x{last['height']} {last['encoding']} "
                     f"step={last['step']} bytes={last['data_len']}" if last else "-"),
            "note": note,
        })
    return rows


def print_table(args, rows, elapsed):
    print(f"\n===== ROS2 image validation ({args.router_ip}:{args.router_port}, "
          f"domain={args.domain_id}, {elapsed:.0f}s window, require={args.require}) =====")
    for r in rows:
        print(
            f"{'GREEN' if r['green'] else 'RED  '} "
            f"{r['name']:<12} {r['topic']:<34} "
            f"frames={r['frames']:<3} disc={'Y' if r['discovered'] else 'n'} "
            f"[{r['dims']}] {r['note']}"
        )
    green_n = sum(1 for r in rows if r["green"])
    print("-" * 60)
    print(f"GREEN: {green_n}/{len(rows)} camera-capable Pis (require={args.require})")


def write_report(args, rows, elapsed) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime())
    green_n = sum(1 for r in rows if r["green"])
    lines = [
        "# pgwaam ROS2 image validation report",
        "",
        "> AUTO-GENERATED by `scripts/validate_ros2_image.py` — a real plain-zenoh",
        "> subscribe + rosbags CDR decode against the live shop router. Refresh:",
        "> `ansible-playbook playbooks/validate_ros2_image.yml`",
        "",
        f"- captured: {stamp}",
        f"- router: `{args.router_ip}:{args.router_port}` (domain {args.domain_id})",
        f"- window: {elapsed:.0f}s (requested {args.duration}s), expected encoding `{args.encoding}`",
        f"- gate level: `--require {args.require}`",
        "",
        "A Pi is GREEN when a fresh `rgb8` `sensor_msgs/msg/Image` decoded during the",
        "window (`--require frames`), or — with `--require discovery` — when a publisher",
        "for the topic is at least declared on the router (liveliness). Real frames only",
        "flow on a capture trigger, so `discovered` without `frames` is reported honestly.",
        "",
        "| status | pi | topic | frames | discovered | last frame | note |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        status = "🟢 GREEN" if r["green"] else "🔴 RED"
        disc = "yes" if r["discovered"] else "no"
        lines.append(
            f"| {status} | `{r['name']}` | `{r['topic']}` | {r['frames']} | "
            f"{disc} | `{r['dims']}` | {r['note']} |"
        )
    lines += ["", f"**GREEN: {green_n}/{len(rows)} camera-capable Pis "
                  f"(`--require {args.require}`).**", ""]
    with open(args.report, "w") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
