"""Command line entry point: ``python -m sam3_wand_engine``.

``--stdio`` (default) runs the pipe worker that the Krita plug-in starts as
its child process.  ``--check`` prints a diagnosis of the installation.
Nothing here listens on a network port.
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import platform
import sys

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sam3-wand-engine",
        description="SAM 3.1 (sam3.1_multiplex.pt) engine for the Krita SAM3 Magic Wand plug-in",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="run the pipe worker (default; started by Krita)")
    mode.add_argument("--check", action="store_true", help="diagnose the installation and exit")
    p.add_argument(
        "--checkpoint",
        default=os.environ.get("SAM3_CHECKPOINT"),
        help="path to sam3.1_multiplex.pt (default: $SAM3_CHECKPOINT, ./models/, ~/.cache/sam3-magic-wand/)",
    )
    p.add_argument("--engine", default="sam3.1", choices=["sam3.1", "mock"], help="'mock' = colour wand without a model, for testing")
    p.add_argument("--bpe", default=None, help="BPE vocabulary (default: bundled with sam3)")
    p.add_argument("--max-images", type=int, default=3, help="images kept in GPU memory (LRU)")
    p.add_argument("--max-objects", type=int, default=64, help="objects per image in the SAM session")
    p.add_argument("--concept-threshold", type=float, default=0.3, help="lowest instance score returned for text prompts")
    p.add_argument("--fa3", choices=["auto", "on", "off"], default="auto", help="FlashAttention 3")
    p.add_argument("--compile", action="store_true", help="torch.compile the model (slow start, faster clicks)")
    p.add_argument("--log-level", default=os.environ.get("SAM3_WAND_LOG", "INFO"))
    p.add_argument("--version", action="version", version=__version__)
    return p


def _engine_factory(args):
    from .engines import create_engine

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

    return factory


def check(args) -> int:
    """Print what works and what does not; exit code 0 = ready to use."""
    ok = True

    def line(status: str, what: str, detail: str = "") -> None:
        print(f"[{status:^4}] {what}" + (f": {detail}" if detail else ""), flush=True)

    line("info", "engine", __version__)
    line("info", "python", f"{sys.version.split()[0]} ({platform.platform()}) {sys.executable}")
    for mod in ("numpy", "scipy", "PIL"):
        try:
            m = importlib.import_module(mod)
            line("ok", mod, getattr(m, "__version__", ""))
        except Exception as exc:
            ok = False
            line("NG", mod, str(exc))
    if args.engine == "mock":
        line("ok", "engine", "mock (no model)")
        return 0 if ok else 1
    try:
        import torch

        line("ok", "torch", torch.__version__)
        if torch.cuda.is_available():
            line("ok", "CUDA", f"{torch.version.cuda} / {torch.cuda.get_device_name()}")
            free, total = torch.cuda.mem_get_info()
            line("info", "GPU memory", f"{free / 2**30:.1f} GiB free of {total / 2**30:.1f} GiB")
        else:
            ok = False
            line("NG", "CUDA", "no CUDA device visible to PyTorch (SAM 3.1 needs an NVIDIA GPU)")
    except Exception as exc:
        ok = False
        line("NG", "torch", str(exc))
    for mod, need in (("sam3", True), ("triton", False), ("flash_attn_interface", False)):
        try:
            importlib.import_module(mod)
            line("ok", mod)
        except Exception as exc:
            if need:
                ok = False
            line("NG" if need else "--", mod, str(exc) if need else "not installed (optional)")
    from .engines.sam31 import find_default_checkpoint

    ckpt = args.checkpoint or find_default_checkpoint()
    if ckpt and os.path.isfile(ckpt):
        line("ok", "checkpoint", f"{ckpt} ({os.path.getsize(ckpt) / 2**30:.2f} GiB)")
    else:
        ok = False
        line("NG", "checkpoint", f"sam3.1_multiplex.pt not found ({ckpt or 'set SAM3_CHECKPOINT or use --checkpoint'})")
    print("READY" if ok else "NOT READY", flush=True)
    return 0 if ok else 1


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        return check(args)
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    from .worker import run_stdio

    return run_stdio(_engine_factory(args), max_images=args.max_images)


if __name__ == "__main__":
    sys.exit(main())
