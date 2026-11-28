"""Ephemeral CONNECT-only egress gate. No credentials, request bodies, or logs."""
import ipaddress
import os
import select
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = frozenset(os.environ["MODEL_HOSTS"].split(","))


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        host, sep, port = self.path.partition(":")
        if not sep or port != "443" or host not in ALLOWED:
            self.send_error(403)
            return
        upstream = None
        try:
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            for family, kind, proto, _, address in addresses:
                if not ipaddress.ip_address(address[0]).is_global:
                    continue
                candidate = socket.socket(family, kind, proto)
                candidate.settimeout(15)
                try:
                    candidate.connect(address)
                    upstream = candidate
                    break
                except OSError:
                    candidate.close()
            if upstream is None:
                self.send_error(502)
                return
            self.send_response(200, "Connection established")
            self.end_headers()
            peers = [self.connection, upstream]
            while True:
                ready, _, _ = select.select(peers, [], [], 120)
                if not ready:
                    return
                for source in ready:
                    chunk = source.recv(65536)
                    if not chunk:
                        return
                    (upstream if source is self.connection else self.connection).sendall(chunk)
        except OSError:
            return
        finally:
            if upstream:
                upstream.close()


ThreadingHTTPServer(("0.0.0.0", 3128), Proxy).serve_forever()
