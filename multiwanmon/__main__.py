"""Entry point: python3 -m multiwanmon [--port 8926] [--data /data] [--demo | --no-docker]"""

import argparse
import sys
import threading
import zoneinfo

from pathlib import Path

from . import __version__, auth, demo, dockerapi, live, mailer, monitor, net, prober, store, web


def announcer(config, backend_zone, outbox):
    """What happens when a link changes state: one log line, and the email if switched on."""
    def announce(event, status) -> None:
        settings = config.get()
        try:
            zone = zoneinfo.ZoneInfo(settings.get("timezone") or backend_zone())
        except (KeyError, ValueError, OSError):
            zone = None
        moment = event.ended or event.started
        now = " · ".join("{} {}".format(wan.label, wan.state.upper()) for wan in status)
        print("multiwanmon: {:%Y-%m-%d %H:%M:%S} {} {}. Now: {}".format(
            moment.astimezone(zone), event.label, event.kind.upper(), now), flush=True)
        email = settings["email"]
        if email["enabled"]:
            outbox.add(*mailer.alert(event, status, email["language"], zone))
    return announce


def main() -> int:
    parser = argparse.ArgumentParser(prog="multiwanmon", description="Multi-WAN link monitor")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on")
    parser.add_argument("--port", type=int, default=8926, help="port of the web UI")
    parser.add_argument("--data", default="/data", help="directory holding config.json")
    parser.add_argument("--demo", action="store_true",
                        help="development only: serve the UI with simulated data")
    parser.add_argument("--no-docker", action="store_true",
                        help="development only: real tests on a Linux host without Docker. "
                             "Nothing is configured on the network, so every interface IP "
                             "must already be an address of this machine")
    parser.add_argument("--reset-password", action="store_true",
                        help="remove the admin password and exit; the web UI then asks for "
                             "a new one. Other settings are kept")
    parser.add_argument("--reset-all", action="store_true",
                        help="erase every setting, password included, and exit; the web UI "
                             "then asks for a new password")
    args = parser.parse_args()

    if args.reset_password:
        store.Store(args.data).update(lambda config: config.__setitem__("auth", None))
        print("multiwanmon: password removed. Open the web UI to set a new one.")
        return 0

    if args.reset_all:
        store.Store(args.data).erase()
        (Path(args.data) / "state.json").unlink(missing_ok=True)
        print("multiwanmon: every setting was erased. Open the web UI to start again.")
        return 0

    config = store.Store(args.data)
    stop = threading.Event()
    if args.demo:
        backend = demo.DemoBackend(config)
    else:
        if args.no_docker:
            network, prepare = net.HostNetwork(), None
        else:
            network = net.DockerNetwork(dockerapi.Docker(), config)
            prepare = network.sync
        outbox = mailer.Outbox(config)
        watcher = monitor.Monitor(config, prober.probe, prepare=prepare,
                                  on_event=announcer(config, network.host_timezone, outbox),
                                  state_file=Path(args.data) / "state.json")
        backend = live.LiveBackend(config, network, watcher, outbox)
        threading.Thread(target=watcher.run, args=(stop,), daemon=True).start()
        threading.Thread(target=outbox.run, args=(stop,), daemon=True).start()
    app = web.App(store=config, backend=backend, sessions=auth.Sessions(), demo=args.demo)
    server = web.make_server(args.host, args.port, app)
    mode = " (demo mode)" if args.demo else " (no Docker)" if args.no_docker else ""
    print(f"multiwanmon {__version__}: listening on http://{args.host}:{args.port}{mode}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
