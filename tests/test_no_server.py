"""Requirement: no server.  Nothing in the engine or the plug-in may open a
network socket; the engine talks to Krita only through stdin/stdout."""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN = re.compile(
    r"^\s*(import|from)\s+(socket|socketserver|http\.server|http\.client|asyncio|aiohttp|flask|fastapi|uvicorn|zmq|xmlrpc|multiprocessing\.connection)\b"
    r"|QTcpServer|QLocalServer|QTcpSocket|QNetworkAccessManager|\.listen\(|\.bind\(\(",
    re.M,
)


def test_no_network_code():
    offenders = []
    for base in ("engine/sam3_wand_engine", "krita/sam3_magic_wand"):
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, base)):
            for f in files:
                if f.endswith(".py"):
                    path = os.path.join(dirpath, f)
                    with open(path, encoding="utf-8") as fh:
                        for m in FORBIDDEN.finditer(fh.read()):
                            offenders.append(f"{os.path.relpath(path, ROOT)}: {m.group(0).strip()}")
    assert not offenders, offenders
