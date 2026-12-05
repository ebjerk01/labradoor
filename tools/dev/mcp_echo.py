#!/usr/bin/env python3
"""Phase 0 test MCP server (stdio, newline-delimited JSON-RPC, stdlib only). Seed of connectors/ai/lab_mcp.py.
Tools: echo {text} -> text; sleep {seconds} -> waits (tool-timeout test). Logs every request to $MCP_LOG if set."""
import json
import os
import sys
import time

TOOLS = [
    {"name": "echo", "description": "Returns the text you send. Use it when asked to test the lab tool.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                     "additionalProperties": False}},
    {"name": "sleep", "description": "Waits the given number of seconds, then answers 'slept N'.",
     "inputSchema": {"type": "object", "properties": {"seconds": {"type": "integer", "minimum": 0, "maximum": 900}},
                     "required": ["seconds"], "additionalProperties": False}},
]
LOG = os.environ.get("MCP_LOG")


def log(obj):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), **obj}) + "\n")


def reply(rid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": rid}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def call(name, args):
    if name == "echo":
        return f"echo: {args.get('text', '')}"
    if name == "sleep":
        n = max(0, min(int(args.get("seconds", 0)), 900))
        time.sleep(n)
        return f"slept {n}"
    raise KeyError(name)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        log({"in": req})
        method, rid, params = req.get("method"), req.get("id"), req.get("params") or {}
        if rid is None:          # notification (initialized, cancelled ...)
            continue
        if method == "initialize":
            reply(rid, {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                        "capabilities": {"tools": {}}, "serverInfo": {"name": "lab", "version": "0.0.1"}})
        elif method == "ping":
            reply(rid, {})
        elif method == "tools/list":
            reply(rid, {"tools": TOOLS})
        elif method == "tools/call":
            try:
                text = call(params.get("name"), params.get("arguments") or {})
                reply(rid, {"content": [{"type": "text", "text": text}], "isError": False})
            except KeyError:
                reply(rid, error={"code": -32602, "message": f"unknown tool {params.get('name')}"})
        else:
            reply(rid, error={"code": -32601, "message": f"method not found: {method}"})


if __name__ == "__main__":
    main()
