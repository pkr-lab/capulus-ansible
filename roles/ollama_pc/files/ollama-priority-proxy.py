#!/usr/bin/env python3
import http.client
import ipaddress
import json
import os
import select
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "11435"))
BIND_ADDRESS = os.environ.get("BIND_ADDRESS", "0.0.0.0")
UPSTREAM_HOST = os.environ.get("UPSTREAM_HOST", "127.0.0.1")
UPSTREAM_PORT = int(os.environ.get("UPSTREAM_PORT", "11434"))
QUIET_SECONDS = float(os.environ.get("QUIET_SECONDS", "30"))
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "0.5"))
MAX_WAIT_SECONDS = float(os.environ.get("MAX_WAIT_SECONDS", "1800"))
PROC_FILES = os.environ.get("PROC_FILES", "/proc/net/tcp /proc/net/tcp6").split()
MAX_BODY = 4 * 1024 * 1024

last_foreign = 0.0
lock = threading.Lock()
turn = threading.Lock()


def log(msg):
    print(f"ollama-priority-proxy: {msg}", file=sys.stderr, flush=True)


def parse_address(value):
    raw = bytes.fromhex(value)
    packed = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    address = ipaddress.ip_address(packed)
    return getattr(address, "ipv4_mapped", None) or address


def foreign_connected():
    for path in PROC_FILES:
        try:
            with open(path) as handle:
                lines = handle.readlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 4 or fields[3] != "01":
                continue
            if int(fields[1].rsplit(":", 1)[1], 16) != UPSTREAM_PORT:
                continue
            if not parse_address(fields[2].rsplit(":", 1)[0]).is_loopback:
                return True
    return False


def observe():
    global last_foreign
    busy = foreign_connected()
    if busy:
        with lock:
            last_foreign = time.monotonic()
    return busy


def others_active():
    if observe():
        return True
    return last_foreign > 0 and time.monotonic() - last_foreign < QUIET_SECONDS


def watch_others():
    while True:
        observe()
        time.sleep(POLL_SECONDS)


def gone(sock):
    readable, _, _ = select.select([sock], [], [], 0)
    if not readable:
        return False
    try:
        return sock.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


class ClientGone(Exception):
    pass


class Handler(BaseHTTPRequestHandler):
    server_version = "ollama-priority-proxy/1.0"

    def log_message(self, format, *args):
        pass

    def reply(self, status, body, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def forward(self, method, path, body=None):
        upstream = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=900)
        try:
            upstream.request(method, path, body=body, headers={"Content-Type": "application/json"})
            response = upstream.getresponse()
            self.reply(response.status, response.read())
        except OSError:
            self.reply(502, b'{"error":"ollama unreachable"}')
        finally:
            upstream.close()

    def do_GET(self):
        if self.path not in ("/api/tags", "/api/ps"):
            return self.reply(404, b'{"error":"not found"}')
        self.forward("GET", self.path)

    def do_POST(self):
        if self.path != "/api/chat":
            return self.reply(404, b'{"error":"not found"}')
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            messages = payload["messages"]
            if not isinstance(messages, list):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.reply(400, b'{"error":"invalid request"}')
        if not messages:
            if others_active():
                return self.reply(200, b'{"done":true}')
            return self.forward("POST", "/api/chat", json.dumps(payload).encode())
        try:
            self.stream(payload)
        except (ClientGone, BrokenPipeError, ConnectionResetError):
            pass

    def emit(self, chunk):
        if not self.started:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            self.started = True
        self.wfile.write(json.dumps(chunk).encode() + b"\n")
        self.wfile.flush()

    def wait_for_turn(self, deadline):
        announced = False
        while True:
            if gone(self.connection):
                raise ClientGone
            if not others_active() and turn.acquire(blocking=False):
                return True
            if not announced:
                self.emit({"queued": True, "done": False})
                announced = True
            if time.monotonic() > deadline:
                return False
            time.sleep(POLL_SECONDS)

    def stream(self, payload):
        self.started = False
        payload["stream"] = True
        history = payload["messages"]
        answer = ""
        deadline = time.monotonic() + MAX_WAIT_SECONDS
        while True:
            if not self.wait_for_turn(deadline):
                return self.emit({"error": "Der PC ist noch mit anderen Aufgaben belegt. Bitte später erneut versuchen."})
            try:
                if answer:
                    payload["messages"] = history + [{"role": "assistant", "content": answer}]
                answer, preempted = self.generate(payload, answer)
            finally:
                turn.release()
            if not preempted:
                return None
            log("zurückgestellt, ein anderer Aufrufer hat Vorrang")

    def generate(self, payload, answer):
        upstream = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=900)
        finished = threading.Event()
        preempted = threading.Event()
        try:
            upstream.request("POST", "/api/chat", body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            sock = upstream.sock

            def watch():
                while not finished.wait(POLL_SECONDS):
                    if observe():
                        preempted.set()
                    elif not gone(self.connection):
                        continue
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

            threading.Thread(target=watch, daemon=True).start()
            response = upstream.getresponse()
            if response.status != 200:
                if self.started:
                    self.emit({"error": f"Ollama antwortet mit Status {response.status}"})
                else:
                    self.reply(response.status, response.read())
                return answer, False
            for line in response:
                if not line.endswith(b"\n"):
                    break
                chunk = json.loads(line)
                answer += chunk.get("message", {}).get("content", "")
                self.emit(chunk)
                if chunk.get("done") or chunk.get("error"):
                    return answer, False
        except (BrokenPipeError, ConnectionResetError, http.client.HTTPException, OSError, ValueError) as exc:
            if not preempted.is_set():
                log(f"abbruch: {exc}")
        finally:
            finished.set()
            upstream.close()
        if preempted.is_set():
            return answer, True
        if gone(self.connection):
            raise ClientGone
        self.emit({"error": "Die Verbindung zu Ollama ist abgebrochen."})
        return answer, False


def main():
    threading.Thread(target=watch_others, daemon=True).start()
    server = ThreadingHTTPServer((BIND_ADDRESS, PORT), Handler)
    log(f"lauscht auf {BIND_ADDRESS}:{PORT}, Ollama {UPSTREAM_HOST}:{UPSTREAM_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
