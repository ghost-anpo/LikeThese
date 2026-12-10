#!/usr/bin/env python3
"""Windows loopback TCP bridge to the token-protected WSL review server."""

from __future__ import annotations

import argparse
import ipaddress
import socket
import socketserver
import threading


class LoopbackProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ProxyHandler(socketserver.BaseRequestHandler):
    @staticmethod
    def _relay(source: socket.socket, destination: socket.socket) -> None:
        try:
            while True:
                data = source.recv(1024 * 1024)
                if not data:
                    break
                destination.sendall(data)
        except (ConnectionError, OSError, TimeoutError):
            return

    def handle(self) -> None:
        server = self.server
        assert isinstance(server, LoopbackProxy)
        shutdown_requested = False
        try:
            upstream = socket.create_connection(server.target, timeout=10)
            upstream.settimeout(None)
            first = self.request.recv(65536)
            if not first:
                upstream.close()
                return
            shutdown_requested = b"POST /api/shutdown " in first[:4096]
            upstream.sendall(first)
            request_thread = threading.Thread(
                target=self._relay, args=(self.request, upstream), daemon=True,
            )
            request_thread.start()
            try:
                self._relay(upstream, self.request)
            finally:
                try:
                    self.request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    upstream.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                upstream.close()
                request_thread.join(timeout=1)
        except (ConnectionError, OSError, TimeoutError):
            return
        finally:
            if shutdown_requested:
                threading.Thread(target=server.shutdown, daemon=True).start()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen-port", type=int, required=True)
    parser.add_argument("--target-host", required=True)
    parser.add_argument("--target-port", type=int, required=True)
    arguments = parser.parse_args()
    target_ip = ipaddress.ip_address(arguments.target_host)
    if not (target_ip.is_private or target_ip.is_loopback):
        raise ValueError("WSL review target must be a private local address")
    if not 1024 <= arguments.listen_port <= 65535 or not 1024 <= arguments.target_port <= 65535:
        raise ValueError("review proxy port is outside the allowed range")
    with LoopbackProxy(("127.0.0.1", arguments.listen_port), ProxyHandler) as server:
        server.target = (arguments.target_host, arguments.target_port)
        server.serve_forever(poll_interval=0.25)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
