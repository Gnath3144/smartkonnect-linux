"""Command-line interface for SmartKonnect for Linux."""

from __future__ import annotations

import argparse
import json

from .discovery import discover_adb_devices
from .drivers import check_all_drivers


def main() -> None:
    parser = argparse.ArgumentParser(prog="smartkonnect-cli", description="SmartKonnect for Linux CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("drivers", help="Check Pop!_OS driver & kernel module status")
    sub.add_parser("devices", help="List connected Motorola/Lenovo ADB devices")

    args = parser.parse_args()
    if args.cmd == "drivers":
        results = [vars(r) for r in check_all_drivers()]
        print(json.dumps(results, indent=2))
    elif args.cmd == "devices":
        devs = [d.to_dict() for d in discover_adb_devices()]
        print(json.dumps(devs, indent=2))


if __name__ == "__main__":
    main()
