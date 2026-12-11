"""CLI: check / watch / report / mcp."""
import argparse
import json
import sys
import time

from .agent import TrapCheckAgent
from .mcp_server import MCPServer
from .render import render_html, render_text


def main(argv=None, agent=None):
    parser = argparse.ArgumentParser(prog="trapcheck",
        description="TrapCheck Agent — autonomous due diligence for Solana long-tail tokens. "
                    "Data: CoinGecko onchain (GeckoTerminal) + Solana RPC.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check", help="dossier for a mint or ticker")
    p.add_argument("query")
    p.add_argument("--json", action="store_true", help="emit dossier JSON")
    p.add_argument("--html", metavar="FILE", help="also write HTML dossier")

    p = sub.add_parser("report", help="write an HTML dossier file")
    p.add_argument("query")
    p.add_argument("-o", "--out", default="trapcheck-report.html")

    p = sub.add_parser("watch", help="watchlist operations")
    wsub = p.add_subparsers(dest="watch_cmd", required=True)
    w = wsub.add_parser("add"); w.add_argument("query")
    wsub.add_parser("list")
    w = wsub.add_parser("remove"); w.add_argument("mint")
    w = wsub.add_parser("scan", help="re-check watchlist, alert on state change")
    w.add_argument("--reserve-drop-pct", type=float, default=20.0)
    w.add_argument("--volume-spike-x", type=float, default=3.0)
    w.add_argument("--interval", type=int, default=0, help="seconds between scans (0 = once)")
    w.add_argument("--iterations", type=int, default=1)

    sub.add_parser("mcp", help="run the MCP server on stdio")
    args = parser.parse_args(argv)
    agent = agent or TrapCheckAgent()

    if args.cmd == "check":
        dossier = agent.check(args.query)
        print(json.dumps(dossier, indent=2) if args.json else render_text(dossier))
        if args.html:
            with open(args.html, "w") as fh:
                fh.write(render_html(dossier))
            print(f"HTML dossier: {args.html}", file=sys.stderr)
        return 0
    if args.cmd == "report":
        dossier = agent.check(args.query)
        with open(args.out, "w") as fh:
            fh.write(render_html(dossier))
        print(f"{dossier['verdict']} ({dossier['score']}/100) — wrote {args.out}")
        return 0
    if args.cmd == "watch":
        if args.watch_cmd == "add":
            print(json.dumps(agent.watchlist_add(args.query), indent=2))
        elif args.watch_cmd == "list":
            print(json.dumps(agent.watchlist_list(), indent=2))
        elif args.watch_cmd == "remove":
            print(json.dumps(agent.watchlist_remove(args.mint), indent=2))
        elif args.watch_cmd == "scan":
            for i in range(max(1, args.iterations)):
                result = agent.watchlist_scan(reserve_drop_pct=args.reserve_drop_pct,
                                              volume_spike_x=args.volume_spike_x)
                print(json.dumps(result, indent=2))
                if result["alert_count"]:
                    print(f"ALERTS: {result['alert_count']}", file=sys.stderr)
                if args.interval and i + 1 < args.iterations:
                    time.sleep(args.interval)
        return 0
    if args.cmd == "mcp":
        MCPServer(agent).serve()
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
