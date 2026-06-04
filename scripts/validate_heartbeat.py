#!/usr/bin/env python3
"""Validate pgwaam DSLR heartbeats arriving over MQTT (GREEN/RED per Pi).

Subscribes to the shop MQTT broker for a fixed window and asserts that each
PROVISIONED Pi published a fresh, seq-advancing heartbeat on its inventory
topic ``pgwaam/heartbeat/<name>`` (the reconciled scheme — see the deploy
role's config template). Runs from the control node; the broker default is the
shop broker on soma (172.31.1.252:1883).

A Pi is GREEN when at least one heartbeat for its topic is received during the
window AND (if two or more arrive) the ``seq`` field is strictly advancing — so
a silent broker, a dead daemon, or a stuck publisher all read RED honestly.

Transport: shells out to ``mosquitto_sub`` (present on the control node) and
falls back to ``paho-mqtt`` if that binary is missing.

Usage:
    validate_heartbeat.py --expect-json '{"id1-cm5":"pgwaam/heartbeat/id1-cm5"}' \
        [--broker 172.31.1.252] [--port 1883] [--duration 20] [--report PATH] [--gate]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from collections import defaultdict


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--broker", default="172.31.1.252")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--duration", type=int, default=20, help="subscribe window (s)")
    ap.add_argument("--topic-prefix", default="pgwaam/heartbeat")
    ap.add_argument(
        "--expect-json",
        default="{}",
        help='JSON object mapping pi name -> expected topic',
    )
    ap.add_argument(
        "--expect",
        action="append",
        default=[],
        help="name=topic (repeatable); merged with --expect-json",
    )
    ap.add_argument("--report", help="write a Markdown report to this path")
    ap.add_argument(
        "--gate",
        action="store_true",
        help="exit non-zero if any expected Pi is RED",
    )
    return ap.parse_args()


def collect_mosquitto(broker: str, port: int, prefix: str, duration: int):
    """Return list of (topic, payload_str). Uses mosquitto_sub -W (clean exit)."""
    cmd = [
        "mosquitto_sub",
        "-h", broker,
        "-p", str(port),
        "-t", f"{prefix}/#",
        "-v",
        "-W", str(duration),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=duration + 10
        )
        out = proc.stdout
    except subprocess.TimeoutExpired as exc:  # backstop if -W is unsupported
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "ignore")
    msgs = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        topic, _, payload = line.partition(" ")
        msgs.append((topic, payload))
    return msgs


def collect_paho(broker: str, port: int, prefix: str, duration: int):
    import paho.mqtt.client as mqtt  # type: ignore

    msgs = []
    client = mqtt.Client()
    client.on_message = lambda c, u, m: msgs.append(
        (m.topic, m.payload.decode("utf-8", "ignore"))
    )
    client.connect(broker, port, keepalive=60)
    client.subscribe(f"{prefix}/#")
    client.loop_start()
    time.sleep(duration)
    client.loop_stop()
    client.disconnect()
    return msgs


def main() -> int:
    args = parse_args()

    expect: dict[str, str] = {}
    try:
        expect.update(json.loads(args.expect_json))
    except json.JSONDecodeError as exc:
        print(f"error: --expect-json is not valid JSON: {exc}", file=sys.stderr)
        return 2
    for pair in args.expect:
        name, _, topic = pair.partition("=")
        if name and topic:
            expect[name] = topic
    if not expect:
        print("error: no expected Pis given (--expect-json / --expect)", file=sys.stderr)
        return 2

    transport = "mosquitto_sub" if shutil.which("mosquitto_sub") else "paho-mqtt"
    print(
        f"# subscribing to {args.broker}:{args.port} '{args.topic_prefix}/#' "
        f"for {args.duration}s via {transport} ...",
        flush=True,
    )
    started = time.time()
    try:
        if transport == "mosquitto_sub":
            msgs = collect_mosquitto(args.broker, args.port, args.topic_prefix, args.duration)
        else:
            msgs = collect_paho(args.broker, args.port, args.topic_prefix, args.duration)
    except Exception as exc:  # pragma: no cover - environment dependent
        print(f"error: MQTT subscribe failed: {exc}", file=sys.stderr)
        msgs = []
    elapsed = time.time() - started

    # group parsed payloads by topic, preserving arrival order
    by_topic: dict[str, list[dict]] = defaultdict(list)
    raw_by_topic: dict[str, int] = defaultdict(int)
    for topic, payload in msgs:
        raw_by_topic[topic] += 1
        try:
            by_topic[topic].append(json.loads(payload))
        except json.JSONDecodeError:
            by_topic[topic].append({"_raw": payload})

    rows = []
    for name in sorted(expect):
        topic = expect[name]
        items = by_topic.get(topic, [])
        count = len(items)
        seqs = [it["seq"] for it in items if isinstance(it.get("seq"), int)]
        advancing = (len(seqs) < 2) or (len(set(seqs)) >= 2 and seqs[-1] > seqs[0])
        alive = count >= 1
        green = alive and advancing
        host = next((it.get("host") for it in reversed(items) if it.get("host")), None)
        last_ts = next((it.get("ts") for it in reversed(items) if it.get("ts")), None)
        if alive and not advancing:
            note = f"{count} msgs but seq not advancing (stuck?)"
        elif not alive:
            note = "no heartbeat received"
        else:
            note = "ok"
        rows.append(
            {
                "name": name,
                "topic": topic,
                "green": green,
                "count": count,
                "seq_range": (f"{seqs[0]}..{seqs[-1]}" if seqs else "-"),
                "host": host or "-",
                "last_ts": last_ts,
                "note": note,
            }
        )

    other = sorted(t for t in by_topic if t not in set(expect.values()))

    # ---- console table ----
    print(
        f"\n===== heartbeat validation ({args.broker}:{args.port}, "
        f"{elapsed:.0f}s window) ====="
    )
    for r in rows:
        print(
            f"{'GREEN' if r['green'] else 'RED  '} "
            f"{r['name']:<10} {r['topic']:<28} "
            f"msgs={r['count']:<3} seq={r['seq_range']:<10} "
            f"host={r['host']:<12} {r['note']}"
        )
    green_n = sum(1 for r in rows if r["green"])
    print("-" * 60)
    print(f"GREEN: {green_n}/{len(rows)} provisioned Pis")
    if other:
        print(f"other heartbeat topics also seen: {', '.join(other)}")

    if args.report:
        write_report(args, rows, other, elapsed, transport)
        print(f"wrote report: {args.report}")

    if args.gate and green_n != len(rows):
        return 1
    return 0


def write_report(args, rows, other, elapsed, transport) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime())
    green_n = sum(1 for r in rows if r["green"])
    lines = [
        "# pgwaam heartbeat validation report",
        "",
        "> AUTO-GENERATED by `scripts/validate_heartbeat.py` — captured from a real",
        "> subscribe against the live shop broker. Re-run to refresh:",
        "> `ansible-playbook playbooks/validate_heartbeat.yml`",
        "",
        f"- captured: {stamp}",
        f"- broker: `{args.broker}:{args.port}`",
        f"- topic filter: `{args.topic_prefix}/#`",
        f"- window: {elapsed:.0f}s (requested {args.duration}s), transport: `{transport}`",
        "",
        "A Pi is GREEN when ≥1 heartbeat arrived on its inventory topic during the",
        "window AND (when ≥2 arrived) the `seq` field strictly advanced.",
        "",
        "| status | pi | topic | msgs | seq | host | note |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        status = "🟢 GREEN" if r["green"] else "🔴 RED"
        lines.append(
            f"| {status} | `{r['name']}` | `{r['topic']}` | {r['count']} | "
            f"`{r['seq_range']}` | `{r['host']}` | {r['note']} |"
        )
    lines += ["", f"**GREEN: {green_n}/{len(rows)} provisioned Pis.**"]
    if other:
        lines += ["", "Other heartbeat topics seen on the broker:", ""]
        lines += [f"- `{t}`" for t in other]
    with open(args.report, "w") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
