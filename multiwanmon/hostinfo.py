"""Run by multiwanmon inside a short-lived helper container on the host's network.

A container on a bridge network cannot see the host's interfaces, so multiwanmon starts its own
image with `--network host` and /etc mounted read-only at /host/etc, and reads the JSON
printed here.   python3 -m multiwanmon.hostinfo info | arping IFACE IP | ping IFACE TARGET
"""

import json
import os
import subprocess
import sys
import zoneinfo

from . import net, prober


def host_timezone(etc: str = "/host/etc") -> str:
    # /etc/localtime is what the system really uses; /etc/timezone is a legacy copy that some
    # systems leave stale (it may say Etc/UTC while the clock follows another zone).
    candidates = []
    try:
        candidates.append(os.readlink(os.path.join(etc, "localtime")).split("zoneinfo/", 1)[1])
    except (OSError, IndexError):
        pass
    try:
        with open(os.path.join(etc, "timezone"), encoding="utf-8") as file:
            candidates.append(file.read().strip())
    except OSError:
        pass
    for name in candidates:
        try:
            zoneinfo.ZoneInfo(name)
            return name
        except (KeyError, ValueError, OSError):
            continue
    return "UTC"


def main(args: list[str]) -> int:
    if args[:1] == ["info"]:
        result = {"interfaces": net.HostNetwork().interfaces(), "timezone": host_timezone()}
    elif args[:1] == ["arping"] and len(args) == 3:
        # Duplicate address detection: exit status 1 means somebody answered.
        try:
            done = subprocess.run(["arping", "-D", "-q", "-c", "2", "-w", "3", "-I", args[1],
                                   args[2]], capture_output=True, timeout=10)
            result = {"in_use": done.returncode == 1}
        except (OSError, subprocess.SubprocessError):
            result = {"in_use": False}
    elif args[:1] == ["ping"] and len(args) == 3:
        result = {"answered": prober.probe([args[1]], [args[2]], 2)[args[1]][0][1]}
    else:
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
