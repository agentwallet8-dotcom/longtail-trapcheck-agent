"""MCP server (stdio, JSON-RPC 2.0) so other agents can call TrapCheck.

Tools: check_token, watchlist_add, watchlist_scan, watchlist_list.
Implements initialize / ping / tools/list / tools/call per MCP spec
(protocol 2024-11-05). Stdlib only.
"""
import json
import sys

from .agent import TrapCheckAgent

TOOLS = [
    {"name": "check_token",
     "description": "Run TrapCheck due diligence on a Solana token (mint address or ticker). "
                    "Returns a GO/CAUTION/BLOCK dossier with evidence-cited findings.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Solana mint address or ticker symbol"}},
         "required": ["query"]}},
    {"name": "watchlist_add",
     "description": "Add a Solana token (mint or ticker) to the TrapCheck watchlist and snapshot it.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}}, "required": ["query"]}},
    {"name": "watchlist_scan",
     "description": "Re-check every watchlist token; alert on authority change, liquidity drop, "
                    "volume spike, price move, or verdict change.",
     "inputSchema": {"type": "object", "properties": {
         "reserve_drop_pct": {"type": "number", "default": 20},
         "volume_spike_x": {"type": "number", "default": 3}}}},
    {"name": "watchlist_list",
     "description": "List watchlist entries with their last snapshot.",
     "inputSchema": {"type": "object", "properties": {}}},
]


class MCPServer:
    def __init__(self, agent=None):
        self.agent = agent or TrapCheckAgent()

    def handle(self, msg):
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05",
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "trapcheck-agent", "version": "1.0.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self._call(msg.get("params") or {})
            else:
                return {"jsonrpc": "2.0", "id": mid,
                        "error": {"code": -32601, "message": f"method not found: {method}"}}
        except Exception as exc:  # tool errors surface as isError content
            result = {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _call(self, params):
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "check_token":
            out = self.agent.check(args["query"])
        elif name == "watchlist_add":
            out = self.agent.watchlist_add(args["query"])
        elif name == "watchlist_scan":
            out = self.agent.watchlist_scan(
                reserve_drop_pct=float(args.get("reserve_drop_pct", 20)),
                volume_spike_x=float(args.get("volume_spike_x", 3)))
        elif name == "watchlist_list":
            out = {"entries": self.agent.watchlist_list()}
        else:
            return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
        return {"content": [{"type": "text", "text": json.dumps(out, indent=2)}],
                "structuredContent": out, "isError": False}

    def serve(self, stdin=None, stdout=None):
        stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            resp = self.handle(msg)
            if resp is not None:
                stdout.write(json.dumps(resp) + "\n")
                stdout.flush()
