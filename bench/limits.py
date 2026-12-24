#!/usr/bin/env python3
"""Checks that need a server of their own: limits.py <server binary>, with the arena server's CERTS and DATASET set.
One has few descriptors, the other a short idle limit."""
import os, resource, socket, ssl, subprocess, sys, tempfile, threading, time

HOST = "127.0.0.1"
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE; CTX.set_alpn_protocols(["http/1.1"])
BIG = 300 << 20

def serve(static, fds=None, **env):
    pre = (lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (fds, fds))) if fds else None
    # The kernel takes a killed server's io_uring apart in the background, listener included: a client
    # that connects in those milliseconds gets the old one, and is reset.
    for _ in range(100):
        try: socket.create_connection((HOST, 8080), 1).close(); time.sleep(.01)
        except OSError: break
    p = subprocess.Popen([sys.argv[1]], env={**os.environ, "WORKERS": "1", "STATIC": static, **env}, preexec_fn=pre, stdout=subprocess.DEVNULL)
    for _ in range(100):
        try: socket.create_connection((HOST, 8080), 1).close(); return p
        except OSError: time.sleep(.02)
    raise SystemExit("the server did not start")

def ask(s, path): s.sendall(f"GET /static/{path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())

def read(s, rate=None):
    """The body bytes received, reading at most `rate` a second."""
    s.settimeout(10); b = b""
    while b"\r\n\r\n" not in b: b += s.recv(65536)
    head, rest = b.split(b"\r\n\r\n", 1); n = len(rest); size = int(head.lower().split(b"content-length: ")[1].split(b"\r\n")[0]); t = time.time()
    while n < size:
        d = s.recv(1 << 18)
        if not d: break
        n += len(d)
        if rate: time.sleep(max(0, n / rate - (time.time() - t)))
    return head.split()[1], n, size

def few_descriptors(d):
    p = serve(d, fds=64)
    try:
        slow = socket.create_connection((HOST, 8080)); ask(slow, "big"); other = socket.create_connection((HOST, 8080)); time.sleep(.1)
        idle = [socket.create_connection((HOST, 8080)) for _ in range(80)]; time.sleep(.3)
        for name in ("small", "small2"): ask(other, name); got = read(other); assert got == (b"200", 2, 2), got
        got = read(slow); assert got == (b"200", BIG, BIG), got
        for s in idle: s.close()
    finally: p.kill(); p.wait()

def long_download(d):
    """Taken as fast as it comes, and longer than an idle connection may live."""
    p = serve(d, IDLE_MS="1000")
    try:
        out = {}
        def one(tls):
            s = socket.create_connection((HOST, 8081 if tls else 8080)); s = CTX.wrap_socket(s, server_hostname="x") if tls else s
            t = time.time(); ask(s, "huge"); s.settimeout(10); n = 0; buf = bytearray(1 << 20)
            while time.time() - t < 5 and (k := s.recv_into(buf)): n += k
            out[tls] = time.time() - t, n; s.close()
        ts = [threading.Thread(target=one, args=(t,)) for t in (False, True)]; [t.start() for t in ts]; [t.join() for t in ts]
        assert len(out) == 2 and all(v[0] >= 5 for v in out.values()), out
        s = socket.create_connection((HOST, 8080)); s.settimeout(6); assert s.recv(1) == b"", "an idle connection stayed"
    finally: p.kill(); p.wait()

failed = 0
with tempfile.TemporaryDirectory() as d:
    for name, n in (("small", 2), ("small2", 2), ("big", BIG), ("huge", 200 << 30)):
        with open(os.path.join(d, name), "wb") as f: f.truncate(n)  # sparse
    for f in (few_descriptors, long_download):
        try: f(d); print("pass", f.__name__)
        except Exception as e: failed += 1; print("FAIL", f.__name__, type(e).__name__, str(e)[:300])
print("failed:", failed); sys.exit(failed > 0)
