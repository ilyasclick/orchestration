"""MCP-side client for the root-owned tenant HTTP broker."""
from __future__ import annotations

import json
import socket
from pathlib import Path
import uuid

SOCKET = "/run/maestro-voice/broker.sock"


def call(tenant: str, operation: str, args: dict | None = None, timeout: int = 120) -> dict:
    request = {
        "tenant": tenant,
        "operation": operation,
        "args": args or {},
        "request_id": uuid.uuid4().hex,
        "timeout": timeout,
    }
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout + 5)
    try:
        sock.connect(SOCKET)
        sock.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8"))
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if sum(len(x) for x in chunks) > 1048576:
                return {"status": "BROKER_RESPONSE_TOO_LARGE"}
        result = json.loads(b"".join(chunks).decode("utf-8"))
        return result if isinstance(result, dict) else {"status": "BROKER_RESULT_INVALID"}
    except (OSError, ValueError, UnicodeError):
        return {"status": "BROKER_UNAVAILABLE", "transport": "CWA_DIRECT_HTTP", "fallback_used": False}
    finally:
        sock.close()
