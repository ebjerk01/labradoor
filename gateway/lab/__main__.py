import argparse
import sys

ap = argparse.ArgumentParser(prog="python3 -m lab", description="the Labradoor gateway")
ap.add_argument("--demo", action="store_true", help="sample data, no backends, no login, throwaway database "
                "(docs/demo.md); refuses to run on a real installation")
ap.add_argument("--host", default="127.0.0.1", help="demo only: address to listen on (default 127.0.0.1)")
ap.add_argument("--port", type=int, default=8199, help="demo only: port (default 8199)")
args = ap.parse_args()

if args.demo:
    from . import demo
    try:
        demo.prepare(args.host, args.port)   # before config is imported: it reads the environment once
    except demo.NotAllowed as e:
        sys.exit(f"lab --demo: {e}")
    import signal
    # `kill`, systemd and `docker stop` send SIGTERM: leave through sys.exit so the atexit cleanup removes the
    # throwaway directory (it only ran on Ctrl-C before)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    from . import config
    config.DEMO = demo.Demo()

from .server import serve  # noqa: E402

serve()
