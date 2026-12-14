"""Loopback peer for the Rust calendar_python_interop test. EOF stops the process."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import sys
import threading

from firmware.calendar_sync import CalendarHTTP, CalendarSync
from firmware.proposal_rpc import ProposalHTTP, ProposalService


class ReportingCalendar(CalendarSync):
    def accept(self, envelope):
        reply = super().accept(envelope)
        kind = "heartbeat" if "base" in self._decode(envelope) else "snapshot"
        print(json.dumps({"kind": kind, "events": self.status()["events"]}), flush=True)
        return reply


if __name__ == "__main__":
    class Handler(ProposalHTTP, CalendarHTTP, BaseHTTPRequestHandler):
        calendar_sync = ReportingCalendar(sys.argv[1])
        proposals = ProposalService(calendar_sync, lambda: False, prefer_local_llm=False)

        def do_POST(self):
            if not self._proposal_post():
                super().do_POST()

        def do_GET(self):
            if not self._calendar_get():
                self.send_error(404)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(server.server_port, flush=True)
        sys.stdin.read()
        server.shutdown()
