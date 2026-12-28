from __future__ import annotations

import argparse
import json

import uvicorn

from .service import RadarService


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal Timeline global opportunity radar")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="initialize the separate radar development database")
    scan_parser = subparsers.add_parser("scan", help="scan configured public sources")
    scan_parser.add_argument("--source", action="append", dest="source_ids", help="scan only this source ID; repeatable")
    serve_parser = subparsers.add_parser("serve", help="start the local dashboard and API")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8786)

    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run("radar_engine.api:app", host=args.host, port=args.port, reload=False)
        return

    service = RadarService()
    try:
        if args.command == "init":
            print(json.dumps({"database": str(service.store.path), **service.store.counts()}, ensure_ascii=False, indent=2))
        elif args.command == "scan":
            print(json.dumps(service.scan_now(args.source_ids), ensure_ascii=False, indent=2))
    finally:
        service.close()


if __name__ == "__main__":
    main()
