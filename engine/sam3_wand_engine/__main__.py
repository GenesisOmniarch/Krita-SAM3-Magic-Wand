"""Command line entry point: ``python -m sam3_wand_engine``."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sam3-wand-server",
        description="SAM 3.1 Magic Wand inference server for GIMP",
    )
    p.add_argument("--host", default=os.environ.get("SAM3_WAND_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("SAM3_WAND_PORT", "7865")))
    p.add_argument(
        "--checkpoint",
        default=os.environ.get("SAM3_CHECKPOINT"),
        help="path to sam3.1_multiplex.pt (default: $SAM3_CHECKPOINT, ./models/, or Hugging Face)",
    )
    p.add_argument("--engine", default="sam3.1", choices=["sam3.1", "mock"], help="'mock' = no model, for testing")
    p.add_argument("--bpe", default=None, help="BPE vocabulary (default: bundled with sam3)")
    p.add_argument("--max-images", type=int, default=4, help="images kept in memory (LRU)")
    p.add_argument("--max-objects", type=int, default=64, help="objects per image in the SAM session")
    p.add_argument("--concept-threshold", type=float, default=0.3, help="lowest instance score returned for text prompts")
    p.add_argument("--fa3", choices=["auto", "on", "off"], default="auto", help="FlashAttention 3")
    p.add_argument("--compile", action="store_true", help="torch.compile the model (slow start, faster clicks)")
    p.add_argument("--token", default=os.environ.get("SAM3_WAND_TOKEN"), help="require X-Auth-Token header")
    p.add_argument("--log-level", default="INFO")
    p.add_argument("--version", action="version", version=__version__)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("sam3_wand_engine")
    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.token:
        log.warning("listening on %s without --token: anyone on the network can use the server", args.host)

    from .app import serve
    from .engines import create_engine
    from .service import Service

    def factory():
        if args.engine == "mock":
            return create_engine("mock")
        return create_engine(
            "sam3.1",
            checkpoint=args.checkpoint,
            bpe_path=args.bpe,
            max_objects=args.max_objects,
            use_fa3={"auto": None, "on": True, "off": False}[args.fa3],
            compile=args.compile,
            concept_threshold=args.concept_threshold,
        )

    service = Service(factory, max_images=args.max_images)
    httpd = serve(service, args.host, args.port, args.token)
    log.info("SAM3 Magic Wand server %s listening on http://%s:%d", __version__, args.host, args.port)

    def _stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _stop)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        httpd.server_close()
        service.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
