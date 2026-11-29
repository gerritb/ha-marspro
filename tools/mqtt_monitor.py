#!/usr/bin/env python3
"""Listen to one Mars Pro device on the cloud MQTT broker — read-only.

A second, independent listener next to Home Assistant, for protocol research.
It connects with the account's MQTT credentials directly — **no REST login**,
so it does not log the Mars Pro app out — subscribes to the device's UP topic
(and, with --try-down, its DOWN/command topic), and writes every message it
receives to a JSONL file. Nothing is ever written to the device; the only
thing it may publish is a read-only `getConfigFile` request (--read-config).

Credentials: the MQTT username/password stored in Home Assistant's Mars Pro
config entry (`mqtt_user` / `mqtt_pwd`). Give them via the environment
(MARSPRO_MQTT_USER / MARSPRO_MQTT_PWD) or type them at the hidden prompt.
They are never printed or written to the output file.

    python3 tools/mqtt_monitor.py --serial <SERIAL> --model CB43 \
        --try-down --minutes 30 --out mabel_mqtt.jsonl

Stop early with Ctrl-C. Standard library only (reuses discover_device.py).
"""
import argparse
import getpass
import json
import os
import socket
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from discover_device import MQTT_HOST, MQTT_PORT, TOPIC_DOWN, TOPIC_UP, MiniMQTT  # noqa: E402


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def suback_ok(reply: bytes | None) -> str:
    """Describe a SUBACK: granted QoS, or refused (0x80)."""
    if not reply or len(reply) < 3:
        return "no SUBACK (timed out)"
    code = reply[2]
    return "REFUSED (0x80)" if code == 0x80 else f"granted (QoS {code})"


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only Mars Pro MQTT listener")
    parser.add_argument("--serial", required=True, help="device serial, e.g. 1A2B3C4D5E6F")
    parser.add_argument("--model", required=True, help="MQTT model, e.g. CB43 or IHUB10")
    parser.add_argument("--minutes", type=float, default=15)
    parser.add_argument("--out", default="mqtt_monitor.jsonl")
    parser.add_argument("--try-down", action="store_true",
                        help="also subscribe to the DOWN (command) topic")
    parser.add_argument("--read-config", action="store_true",
                        help="send one read-only getConfigFile request at start")
    parser.add_argument("--from-ha-storage", metavar="PATH",
                        help="read ONLY mqtt_user/mqtt_pwd of the marspro entry from HA's "
                             "core.config_entries (e.g. /Volumes/config/.storage/core.config_entries)")
    args = parser.parse_args()

    if args.from_ha_storage:
        try:
            with open(args.from_ha_storage, encoding="utf-8") as handle:
                entries = json.load(handle)["data"]["entries"]
            entry = next(e for e in entries if e.get("domain") == "marspro")
            os.environ["MARSPRO_MQTT_USER"] = entry["data"]["mqtt_user"]
            os.environ["MARSPRO_MQTT_PWD"] = entry["data"]["mqtt_pwd"]
            del entries, entry  # nothing else from that file is kept
        except (OSError, ValueError, KeyError, StopIteration) as err:
            print(f"error: could not read the marspro entry ({type(err).__name__})",
                  file=sys.stderr)
            return 1
        print("credentials: taken from HA's marspro config entry (not shown)")

    try:
        user = os.environ.get("MARSPRO_MQTT_USER") or input("MQTT username (mqtt_user): ").strip()
        pwd = os.environ.get("MARSPRO_MQTT_PWD") or getpass.getpass("MQTT password (mqtt_pwd): ")
    except (EOFError, KeyboardInterrupt):
        print("\nerror: no credentials given (run it in a terminal)", file=sys.stderr)
        return 1
    if not user or not pwd:
        print("error: MQTT username and password are required", file=sys.stderr)
        return 1

    topic_up = TOPIC_UP.format(model=args.model, serial=args.serial)
    topic_down = TOPIC_DOWN.format(model=args.model, serial=args.serial)
    client = MiniMQTT(MQTT_HOST, MQTT_PORT, f"ha-marspro-monitor-{int(time.time())}",
                      user, pwd, keepalive=60)
    counts: dict[str, int] = {}

    with open(args.out, "a", encoding="utf-8") as out:
        def log(kind: str, **fields) -> None:
            out.write(json.dumps({"ts": now(), "kind": kind, **fields},
                                 ensure_ascii=False) + "\n")
            out.flush()

        try:
            code = client.connect()
        except (OSError, TimeoutError) as err:
            print(f"connect failed: {err}", file=sys.stderr)
            log("connect_failed", error=str(err))
            return 1
        print(f"{now()}  CONNACK return code {code}" + ("  (accepted)" if code == 0 else "  (REFUSED)"))
        log("connack", code=code)
        if code != 0:
            return 1

        result = suback_ok(client.subscribe(topic_up))
        print(f"{now()}  subscribe UP   {topic_up}: {result}")
        log("subscribe", topic=topic_up, result=result)
        if args.try_down:
            result = suback_ok(client.subscribe(topic_down))
            print(f"{now()}  subscribe DOWN {topic_down}: {result}")
            log("subscribe", topic=topic_down, result=result)
        if args.read_config:
            client.publish(topic_down, json.dumps(
                {"method": "getConfigFile", "params": {"pid": args.serial}}), qos=1)
            log("sent", method="getConfigFile")

        end = time.time() + args.minutes * 60
        print(f"{now()}  listening for {args.minutes:g} min -> {args.out}  (Ctrl-C to stop)")
        try:
            while time.time() < end:
                for topic, payload in client.collect(min(10.0, max(0.5, end - time.time()))):
                    direction = "DOWN" if "/DOWN/" in topic else "UP"
                    try:
                        body = json.loads(payload)
                    except ValueError:
                        body = payload
                    method = body.get("method", "?") if isinstance(body, dict) else "?"
                    key = f"{direction} {method}"
                    counts[key] = counts.get(key, 0) + 1
                    log("message", direction=direction, topic=topic, method=method, payload=body)
                    if direction == "DOWN" or method not in ("getDevSta",):
                        print(f"{now()}  {key}")
        except KeyboardInterrupt:
            print("\nstopped")
        except (ConnectionError, socket.error) as err:
            print(f"{now()}  connection lost: {err}")
            log("disconnected", error=str(err))
        finally:
            client.close()
            log("summary", counts=counts)

    print("received:", ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())) or "nothing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
