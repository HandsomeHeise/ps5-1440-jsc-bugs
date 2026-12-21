#!/usr/bin/env python3
"""Tiny LAN server for testing the PS5 14.40 probes via the User's Guide WebView.

- HTTPS on 443 serving this repository (directory index: document/en/ps5/)
- UDP DNS on 53 answering any A query with this machine's LAN IP (so
  manuals.playstation.net resolves to us)

Run as root (ports 53/443):
    sudo python3 serve.py
Optional:
    sudo python3 serve.py --ip 192.168.1.50
"""
import argparse
import http.server
import os
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
CERT = os.path.join(ROOT, ".cert.pem")
KEY = os.path.join(ROOT, ".key.pem")


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def ensure_cert():
    if os.path.exists(CERT) and os.path.exists(KEY):
        return
    print("Generating self-signed certificate ...", flush=True)
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", KEY, "-out", CERT, "-days", "365",
        "-subj", "/CN=manuals.playstation.net",
        "-addext", "subjectAltName=DNS:manuals.playstation.net,DNS:*.playstation.net",
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def log_message(self, fmt, *args):
        print("[http] %s" % (fmt % args), flush=True)

    def do_GET(self):
        if self.path.startswith("/beacon/"):
            print("[BEACON] %s" % self.path, flush=True)
            body = b""
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return super().do_GET()


def serve_https(port):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print("[https] serving %s on 0.0.0.0:%d" % (ROOT, port), flush=True)
    srv.serve_forever()


def dns_loop(ip, port=53):
    """Minimal authoritative DNS: answer A with ip, AAAA with NOERROR/no data."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    print("[dns] answering on udp/53 with %s" % ip, flush=True)
    while True:
        try:
            data, addr = sock.recvfrom(512)
        except OSError:
            continue
        try:
            tid = data[:2]
            flags = b"\x81\x80"  # response, no error
            qd = data[4:6]
            # find end of question name
            i = 12
            while i < len(data) and data[i] != 0:
                i += 1 + data[i]
            i += 1
            qtype = struct.unpack(">H", data[i:i + 2])[0]
            qclass = data[i + 2:i + 4]
            question = data[12:i + 4]
            if qtype == 1:  # A
                answer = (b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4)
                          + socket.inet_aton(ip))
                resp = tid + flags + qd + b"\x00\x01\x00\x00\x00\x00" + question + answer
            else:  # AAAA or anything else -> no answer
                resp = tid + flags + qd + b"\x00\x00\x00\x00\x00\x00" + question
            sock.sendto(resp, addr)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default=None, help="LAN IP to answer DNS with")
    ap.add_argument("--https-port", type=int, default=443)
    args = ap.parse_args()
    ip = args.ip or lan_ip()
    ensure_cert()
    t = threading.Thread(target=dns_loop, args=(ip,), daemon=True)
    t.start()
    print("\nPS5 DNS: primary = %s, secondary = 0.0.0.0" % ip, flush=True)
    print("Then open User's Guide on the PS5.\n", flush=True)
    serve_https(args.https_port)


if __name__ == "__main__":
    main()
