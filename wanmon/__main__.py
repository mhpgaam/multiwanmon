"""Entry point: python3 -m wanmon --port 8926 --data /data [--demo]"""

import argparse
import sys

from . import auth, demo, store, web


def main() -> int:
    parser = argparse.ArgumentParser(prog="wanmon", description="Multi-WAN link monitor")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on")
    parser.add_argument("--port", type=int, default=8926, help="port of the web UI")
    parser.add_argument("--data", default="/data", help="directory holding config.json")
    parser.add_argument("--demo", action="store_true",
                        help="development only: serve the UI with simulated data")
    parser.add_argument("--reset-password", action="store_true",
                        help="remove the admin password and exit; the web UI then asks for "
                             "a new one. Restart wanmon afterwards. Other settings are kept")
    args = parser.parse_args()

    if args.reset_password:
        store.Store(args.data).update(lambda config: config.__setitem__("auth", None))
        print("wanmon: password removed. Restart wanmon, then open the web UI to set a new one.")
        return 0

    if not args.demo:
        print("wanmon: only --demo is available at this stage of development", file=sys.stderr)
        return 2

    config = store.Store(args.data)
    app = web.App(store=config, backend=demo.DemoBackend(config),
                  sessions=auth.Sessions(), demo=True)
    server = web.make_server(args.host, args.port, app)
    print(f"wanmon: listening on http://{args.host}:{args.port} (demo mode)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
