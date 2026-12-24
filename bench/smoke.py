#!/usr/bin/env python3
"""End-to-end checks against a running server: smoke.py [host] [h1 h1tls h2c h2tls ports].
STATIC names the directory the server serves, writable here; without it the file checks are skipped. PID is the server's, for the
memory checks.
Needs only the standard library, plus curl with HTTP/2."""
import base64, gzip, hashlib, json, os, random, select, socket, ssl, struct, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
H1, H1S, H2, H2S = (int(p) for p in (sys.argv[2:6] or (8080, 8081, 8082, 8443)))
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE
CTX.set_alpn_protocols(["http/1.1"])

def dial(tls):
    s = socket.create_connection((HOST, H1S if tls else H1), 10)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return CTX.wrap_socket(s, server_hostname="localhost") if tls else s

class Reader:
    def __init__(self, s): self.s, self.b = s, b""
    def more(self):
        d = self.s.recv(262144)
        if not d: raise EOFError(self.b[:80])
        self.b += d
    def take(self, n):
        while len(self.b) < n: self.more()
        r, self.b = self.b[:n], self.b[n:]; return r
    def response(self):
        while b"\r\n\r\n" not in self.b: self.more()
        head, self.b = self.b.split(b"\r\n\r\n", 1)
        lines = head.split(b"\r\n")
        h = {k.lower(): v.strip() for k, v in (l.split(b":", 1) for l in lines[1:])}
        return int(lines[0].split()[1]), h, self.take(int(h.get(b"content-length", 0)))

GET = b"GET /baseline11?a=13&b=42 HTTP/1.1\r\nHost: x\r\n\r\n"
POST = b"POST /baseline11?a=13&b=42 HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n20"
CHUNK = b"POST /baseline11?a=13&b=42 HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n20\r\n0\r\n\r\n"

def basics(tls):
    s = dial(tls); r = Reader(s)
    if tls: assert s.version() == "TLSv1.3" and s.selected_alpn_protocol() == "http/1.1", s.selected_alpn_protocol()
    for wire, want in ((GET, b"55"), (POST, b"75"), (CHUNK, b"75")):
        s.sendall(wire); st, h, b = r.response()
        assert (st, b) == (200, want) and h[b"date"].endswith(b"GMT"), (st, h, b)

def split(tls):
    def one(wire, want, cut):
        s = dial(tls); s.sendall(wire[:cut]); time.sleep(.01); s.sendall(wire[cut:])
        assert Reader(s).response()[2] == want, cut; s.close()
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda a: one(*a), [(w, v, c) for w, v in ((GET, b"55"), (CHUNK, b"75")) for c in range(1, len(w))]))

def pipeline(tls):
    s = dial(tls); r = Reader(s); s.sendall(GET * 1000)
    for _ in range(1000): assert r.response()[2] == b"55"

def delayed_in_order(tls):
    s = dial(tls); r = Reader(s); t = time.time()
    s.sendall(b"GET /delay/60 HTTP/1.1\r\nHost: x\r\n\r\n" + GET + POST)
    got = [r.response()[2] for _ in range(3)]
    assert got == [b"60", b"55", b"75"] and time.time() - t >= .058, (got, time.time() - t)
    s.sendall(b"GET /delay/40 HTTP/1.1\r\nHost: x\r\n\r\n"); time.sleep(.01); s.sendall(GET)
    assert [r.response()[2] for _ in range(2)] == [b"40", b"55"]

def never_early():
    """While other traffic keeps waking the server: a loop that sleeps through hides a rounded-down wait."""
    end = time.time() + 1.2
    def noise():
        s = dial(False)
        while time.time() < end: s.sendall(GET); s.recv(4096)
    busy = [threading.Thread(target=noise) for _ in range(3)]
    for t in busy: t.start()
    s, took = dial(False), []
    while time.time() < end:
        t = time.perf_counter(); s.sendall(b"GET /delay/10 HTTP/1.1\r\nHost: x\r\n\r\n"); s.recv(4096)
        took.append(time.perf_counter() - t)
    for t in busy: t.join()
    assert len(took) > 20 and min(took) >= .01, f"{sum(t < .01 for t in took)} of {len(took)} early, by up to {(.01 - min(took)) * 1000:.2f} ms"

def big_echo(tls):
    # Both ways at once, and from one thread: Python's TLS sockets are not safe to share between two.
    data = os.urandom(8 << 20); s = dial(tls); s.setblocking(False); end = time.time() + 10
    wire = memoryview(b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % len(data) + data); got = bytearray(); at = 0; size = None
    while size is None or len(got) < size:
        assert time.time() < end, f"stuck: sent {at} of {len(wire)}, received {len(got)}"
        moved = False
        if at < len(wire):
            try: at += s.send(wire[at:at + 65536]); moved = True
            except (BlockingIOError, ssl.SSLWantWriteError, ssl.SSLWantReadError): pass
        try:
            d = s.recv(262144); moved = True
            if not d: raise EOFError(bytes(got[:80]))
            got += d
        except (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError): pass
        if size is None and b"\r\n\r\n" in got: size = got.index(b"\r\n\r\n") + 4 + len(data)
        if not moved: select.select([s], [s] if at < len(wire) else [], [], .05)
    assert at == len(wire) and got.startswith(b"HTTP/1.1 200") and got[size - len(data):] == data and len(got) == size

def refuses(tls):
    bad = {b"GET / HTTP/1.1\r\n\r\n": 400, b"GET / HTTP/1.1\nHost: x\n\n": 400, b"GET / HTTP/1.1\r\nHost : x\r\n\r\n": 400,
        b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n20": 400,
        b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n": 400,
        b"GET /nope HTTP/1.1\r\nHost: x\r\n\r\n": 404}
    for wire, want in bad.items():
        s = dial(tls); s.sendall(wire); st = Reader(s).response()[0]; assert st == want, (wire, st)

def slow_chunked(tls):
    """A chunked body sent in many small pieces must cost the server time in proportion to its size."""
    s = dial(tls); r = Reader(s); data = os.urandom(2048); n = 2000; t = time.time()
    s.sendall(b"POST /echo HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n")
    for _ in range(n): s.sendall(b"800\r\n" + data + b"\r\n")
    s.sendall(b"0\r\n\r\n"); assert r.response()[2] == data * n
    return f"{time.time() - t:.2f}s"

def websocket():
    s = dial(False); r = Reader(s); key = base64.b64encode(os.urandom(16))
    s.sendall(b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + key + b"\r\n\r\n")
    st, h, _ = r.response()
    assert st == 101 and h[b"sec-websocket-accept"] == base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
    def send(op, data, fin=True):
        m = os.urandom(4); n = len(data)
        l = bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        s.sendall(bytes([fin << 7 | op]) + l + m + bytes(b ^ m[i & 3] for i, b in enumerate(data)))
    def recv():
        a, n = r.take(2)
        n = struct.unpack(">H", r.take(2))[0] if n == 126 else struct.unpack(">Q", r.take(8))[0] if n == 127 else n
        return a, r.take(n)
    for n in (0, 1, 125, 126, 65535, 65536, 200000):
        d = os.urandom(n); send(2, d); assert recv() == (0x82, d), n
    send(1, b"he", False); send(9, b"p"); send(0, b"llo")
    assert recv() == (0x8a, b"p") and recv() == (0x81, b"hello")
    send(8, struct.pack(">H", 1000)); assert recv()[0] == 0x88 and s.recv(1) == b""

def curl_h2(tls):
    base = f"https://{HOST}:{H2S}" if tls else f"http://{HOST}:{H2}"
    flags = ["--http2", "-k"] if tls else ["--http2-prior-knowledge"]
    def run(*a, data=None): return subprocess.run(["curl", "-sS", "-m", "15", *flags, *a], input=data, capture_output=True, check=True).stdout
    assert run("-w", " %{http_version} %{http_code}", f"{base}/baseline2?a=13&b=42") == b"55 2 200"
    assert run("-d", "20", f"{base}/baseline2?a=13&b=42") == b"75"
    assert run("-o", "/dev/null", "-w", "%{http_code}", f"{base}/nope") == b"404"
    data = os.urandom(3 << 20)
    assert run("--data-binary", "@-", f"{base}/echo", data=data) == data
    t = time.time(); assert run(f"{base}/delay/80") == b"80"; took = time.time() - t
    assert took >= .08, f"delay ignored: {took:.3f}s"

def ask(tls, target, *headers, method="GET", body=b""):
    s = dial(tls); lines = "".join(h + "\r\n" for h in headers)
    s.sendall(f"{method} {target} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(body)}\r\n{lines}\r\n".encode() + body)
    r = Reader(s)
    if method != "HEAD": return r.response()
    while b"\r\n\r\n" not in r.b: r.more()
    s.settimeout(.2)
    try: r.more()
    except TimeoutError: pass
    head, rest = r.b.split(b"\r\n\r\n", 1)
    return int(head.split()[1]), dict((k.lower(), v.strip()) for k, v in (l.split(b":", 1) for l in head.split(b"\r\n")[1:])), rest

def json_routes(tls):
    for n in (0, 1, 50):
        st, h, b = ask(tls, f"/json/{n}?m=3"); d = json.loads(b)
        assert st == 200 and h[b"content-type"] == b"application/json" and d["count"] == n == len(d["items"]), (st, h)
        assert all(i["total"] == i["price"] * i["quantity"] * 3 for i in d["items"]) and b"content-encoding" not in h
    st, h, b2 = ask(tls, "/json/50?m=3", "Accept-Encoding: gzip, br")
    assert h[b"content-encoding"] == b"gzip" and gzip.decompress(b2) == b, h
    assert b"content-encoding" not in ask(tls, "/json/50?m=3", "Accept-Encoding: gzip;q=0")[1]
    doc = {"a": [1, 2, 3, 4], "b": [{"c": []}, None, "\u00e9", 1.5], "d": {}}
    st, _, b = ask(tls, "/json?k=2", method="POST", body=json.dumps(doc).encode())
    assert json.loads(b) == {"a": [2, 1, 4, 3], "b": [None, {"c": []}, 1.5, "\u00e9"], "d": {}}, b
    assert ask(tls, "/json?k=2", method="POST", body=b'{"a":[1}')[0] == 400
    st, h, _ = ask(tls, "/json/5", method="PUT"); assert st == 405 and b"GET" in h[b"allow"]

STATIC = os.environ.get("STATIC")
def files(tls):
    if not STATIC: return "skipped"
    name = f"smoke-{os.getpid()}-{tls}.txt"; path = os.path.join(STATIC, name)
    outside = os.path.join(os.path.dirname(STATIC.rstrip("/")), name)
    try:
        with open(outside, "w") as f: f.write("secret")
        with open(path, "wb") as f: f.write(b"one")
        st, h, b = ask(tls, f"/static/{name}"); assert (st, b, h[b"content-type"]) == (200, b"one", b"text/plain"), (st, h, b)
        assert ask(tls, f"/static/{name}", "If-None-Match: " + h[b"etag"].decode())[0] == 304
        for data in (b"two", b"a longer third"):  # replaced: by the next request
            with open(path + ".new", "wb") as f: f.write(data)
            os.replace(path + ".new", path); assert ask(tls, f"/static/{name}")[2] == data
        with open(path + ".br", "wb") as f: f.write(b"BR")
        st, h, b = ask(tls, f"/static/{name}", "Accept-Encoding: br;q=1, gzip;q=0.8")
        assert (h[b"content-encoding"], h[b"content-type"], b) == (b"br", b"text/plain", b"BR")
        assert ask(tls, f"/static/{name}")[2] == b"a longer third"
        st, h, b = ask(tls, f"/static/{name}", method="HEAD"); assert (st, h[b"content-length"], b) == (200, b"14", b"")
        big = os.urandom(20 << 20)
        with open(path, "wb") as f: f.write(big)
        s = dial(tls); r = Reader(s); one = f"GET /static/{name} HTTP/1.1\r\nHost: x\r\n\r\n".encode()
        s.sendall(one * 5 + GET)  # pipelined, and more than the server will buffer at once
        for _ in range(5): assert r.response()[2] == big
        assert r.response()[2] == b"55"
        os.remove(path); os.remove(path + ".br"); assert ask(tls, f"/static/{name}")[0] == 404
        for t in (f"../{name}", f"%2e%2e/{name}", f"..%2f{name}", f"x/../../{name}", f"/{name}", f"%00{name}", "", "%", f"..\\{name}", "."):
            st, _, b = ask(tls, f"/static/{t}"); assert st in (400, 404) and b != b"secret", (t, st)
    finally:
        for p in (outside, path, path + ".new", path + ".br"):
            if os.path.exists(p): os.remove(p)

def half_closed(tls):
    """A client that says it is done and still listens gets every answer, however its bytes were split."""
    def talk(first, rest, n):
        if not tls:
            s = socket.create_connection((HOST, H1), 10); s.sendall(first); time.sleep(.05); s.sendall(rest); s.shutdown(socket.SHUT_WR)
            r = Reader(s); return [r.response()[2] for _ in range(n)]
        i, o = ssl.MemoryBIO(), ssl.MemoryBIO(); c = CTX.wrap_bio(i, o, server_hostname="x"); s = socket.create_connection((HOST, H1S), 10)
        while True:
            try: c.do_handshake(); s.sendall(o.read()); break
            except ssl.SSLWantReadError: s.sendall(o.read()); i.write(s.recv(65536))
        c.write(first); s.sendall(o.read()); time.sleep(.05); c.write(rest)
        try: c.unwrap()
        except ssl.SSLError: pass
        s.sendall(o.read()); got = b""  # unwrap leaves reading to us: count what still arrives, by size
        while d := s.recv(262144): got += d
        return len(got)
    late = b"GET /delay/80 HTTP/1.1\r\nHost: x\r\n\r\n"
    post = (b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 3000\r\n\r\n", b"y" * 3000)
    if tls: assert talk(*post, 1) > 3000 and talk(late[:9], late[9:] + post[0] + post[1], 2) > 3000
    else: assert talk(*post, 1) == [post[1]] and talk(late[:9], late[9:] + GET, 2) == [b"80", b"55"]

def framing(tls):
    """What HTTP/1.0, proxies and refused uploads depend on."""
    def raw(wire):
        s = dial(tls); s.sendall(wire); return Reader(s).response()
    assert raw(b"GET /baseline11?a=1&b=2 HTTP/1.0\r\nConnection: keep-alive\r\n\r\n")[1][b"connection"] == b"keep-alive"
    assert raw(b"GET /baseline11?a=1&b=2 HTTP/1.0\r\n\r\n")[1][b"connection"] == b"close"
    assert raw(b"GET http://h:1/baseline11?a=1&b=2 HTTP/1.1\r\nHost: h:1\r\n\r\n")[2] == b"3"
    assert raw(b"GET *baseline11 HTTP/1.1\r\nHost: h\r\n\r\n")[0] == 400
    assert raw(b"GET /baseline11?a=1&b=2 HTTP/1.1\r\nHost: x\r\nConnection: Upgrade, HTTP2-Settings\r\nUpgrade: h2c\r\nHTTP2-Settings: AAMAAABk\r\n\r\n")[2] == b"3"
    s = dial(tls); s.sendall(b"POST /echo HTTP/1.0\r\nExpect: 100-continue\r\nContent-Length: 2\r\n\r\n"); time.sleep(.05); s.sendall(b"hi")
    assert Reader(s).response()[::2] == (200, b"hi")
    s = dial(tls); n = 40 << 20; s.sendall(b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % n); s.sendall(bytes(n))
    assert Reader(s).response()[0] == 413

def rss(): return int(subprocess.run(["ps", "-o", "rss=", "-p", PID], capture_output=True, check=True).stdout) >> 10
PID = os.environ.get("PID")
def greedy(tls):
    """Clients that ask for much and read nothing cost the server little."""
    if not PID: return "skipped"
    before = rss(); held = []; ask1 = b"GET /json/50 HTTP/1.1\r\nHost: x\r\n\r\n"
    for _ in range(20):
        s = dial(tls); s.sendall(b"GET /delay/200 HTTP/1.1\r\nHost: x\r\n\r\n" + ask1 * 6000); held.append(s)
    s = dial(tls); s.settimeout(.2); end = time.time() + 3
    try:  # each wake must not make room for more than it used
        while time.time() < end: s.sendall(b"GET /delay/1 HTTP/1.1\r\nHost: x\r\n\r\n" * 500)
    except TimeoutError: pass
    assert ask(tls, "/baseline11?a=1&b=2")[2] == b"3"
    grew = rss() - before; assert grew < 60, f"{grew} MB"
    return f"+{grew} MB"

def big_files():
    """Large files over HTTP/2, more than its window at once, and many side by side."""
    if not STATIC: return "skipped"
    big = os.urandom(50 << 20); name = f"smoke-{os.getpid()}.bin"; path = os.path.join(STATIC, name); before = rss() if PID else 0
    try:
        with open(path, "wb") as f: f.write(big)
        want = hashlib.sha256(big).hexdigest(); urls = [f"http://{HOST}:{H2}/static/{name}"] * 6
        out = subprocess.run(["curl", "-sS", "-m", "60", "--http2-prior-knowledge", "--parallel", "--limit-rate", "200M", *sum((["-o", f"{path}.{i}", u] for i, u in enumerate(urls)), [])], capture_output=True)
        assert out.returncode == 0, out.stderr
        for i in range(6):
            with open(f"{path}.{i}", "rb") as f: assert hashlib.sha256(f.read()).hexdigest() == want, i
        slow = []
        for _ in range(20):
            s = dial(False); s.sendall(f"GET /static/{name} HTTP/1.1\r\nHost: x\r\n\r\n".encode()); slow.append(s)
        time.sleep(.5); s = dial(False); s.sendall(f"HEAD /static/{name} HTTP/1.1\r\nHost: x\r\n\r\n".encode() * 600)
        t = time.time(); assert ask(False, "/baseline11?a=1&b=2")[2] == b"3"; took = time.time() - t
        assert took < .3, f"others waited {took:.2f}s"
        if PID: grew = rss() - before; assert grew < 80, f"{grew} MB"; return f"+{grew} MB"
    finally:
        for p in [path] + [f"{path}.{i}" for i in range(6)]:
            if os.path.exists(p): os.remove(p)

def tls_edges():
    """Old versions, plaintext, a strange ALPN and bytes one at a time are all met properly."""
    def ctx(proto=None, alpn=None):
        c = ssl.create_default_context(); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE
        if proto: c.minimum_version = c.maximum_version = proto
        if alpn: c.set_alpn_protocols(alpn)
        return c
    for c in (ctx(ssl.TLSVersion.TLSv1_2), ctx(alpn=["spdy/1"])):
        try: c.wrap_socket(socket.create_connection((HOST, H1S), 10), server_hostname="x"); assert False, "accepted"
        except ssl.SSLError: pass
    for name in ("x", "localhost", None):
        s = ctx().wrap_socket(socket.create_connection((HOST, H1S), 10), server_hostname=name); s.sendall(GET); assert Reader(s).response()[2] == b"55"
    s = socket.create_connection((HOST, H1S), 10); s.sendall(GET)
    try:
        while s.recv(4096): pass
    except ConnectionError: pass
    i, o = ssl.MemoryBIO(), ssl.MemoryBIO(); c = ctx().wrap_bio(i, o, server_hostname="x"); s = socket.create_connection((HOST, H1S), 10); s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    def drip():
        for b in o.read(): s.sendall(bytes([b])); time.sleep(.0002)
    while True:
        try: c.do_handshake(); drip(); break
        except ssl.SSLWantReadError: drip(); i.write(s.recv(65536))
    c.write(GET + POST); drip(); got = b""
    while got.count(b"HTTP/1.1 200") < 2 or not got.endswith(b"75"):
        try: got += c.read(65536)
        except ssl.SSLWantReadError: i.write(s.recv(65536))
    # Many handshakes at once, some given up half way.
    def one(n):
        s = socket.create_connection((HOST, H1S), 10)
        if n % 3 == 0: s.sendall(b"\x16\x03\x01\x02\x00\x01"); s.close(); return
        s = ctx().wrap_socket(s, server_hostname="x"); s.sendall(GET); assert Reader(s).response()[2] == b"55"; s.close()
    with ThreadPoolExecutor(16) as ex: list(ex.map(one, range(300)))

def hp(name, value): return b"\0" + bytes([len(name)]) + name + bytes([len(value)]) + value

class H2Peer:
    """An HTTP/2 client that grants exactly the credit it is told to."""
    def __init__(self, tls=False, stream=65535, conn=0):
        s = socket.create_connection((HOST, H2S if tls else H2), 10)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if tls:
            c = ssl.create_default_context(); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE; c.set_alpn_protocols(["h2"])
            s = c.wrap_socket(s, server_hostname="x")
        self.s, self.buf, self.got, self.ended, self.reset, self.goaway, self.head, self.each, self.frames = s, b"", {}, set(), {}, None, set(), False, 0
        s.sendall(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + self.frame(4, 0, 0, struct.pack(">HI", 4, stream)) + (self.credit(0, conn) if conn else b""))
    @staticmethod
    def frame(kind, flags, stream, p=b""): return struct.pack(">I", len(p))[1:] + bytes([kind, flags]) + struct.pack(">I", stream) + p
    def credit(self, stream, n): return self.frame(8, 0, stream, struct.pack(">I", n))
    def ask(self, stream, path, method=b"GET", body=b""):
        head = hp(b":method", method) + hp(b":scheme", b"http") + hp(b":path", path.encode()) + hp(b":authority", b"x")
        w = self.frame(1, 4 if body else 5, stream, head)
        for i in range(0, len(body), 16384): w += self.frame(0, int(i + 16384 >= len(body)), stream, body[i:i + 16384])
        self.s.sendall(w)
    def run(self, until, secs=5):
        """Reads frames until `until()` holds; false if that takes too long."""
        end = time.time() + secs
        while not until():
            if time.time() > end or self.goaway is not None: return False
            self.s.settimeout(max(.01, end - time.time()))
            try: d = self.s.recv(1 << 20)
            except TimeoutError: return until()
            if not d: return until()
            self.buf += d; at = 0; back = b""
            while len(self.buf) - at >= 9:
                n = int.from_bytes(self.buf[at:at + 3], "big"); kind, flags = self.buf[at + 3], self.buf[at + 4]
                if len(self.buf) - at < 9 + n: break
                st = int.from_bytes(self.buf[at + 5:at + 9], "big"); p = self.buf[at + 9:at + 9 + n]; at += 9 + n
                if kind == 0:
                    self.frames += 1
                    self.got[st] = self.got.get(st, 0) + n
                    if self.each and n: back += self.credit(0, n) + self.credit(st, n)
                if kind == 1: self.head.add(st)
                if kind in (0, 1) and flags & 1: self.ended.add(st)
                if kind == 3: self.reset[st] = int.from_bytes(p, "big")
                if kind == 4 and not flags & 1: back += self.frame(4, 1, 0)
                if kind == 7: self.goaway = int.from_bytes(p[4:8], "big")
            self.buf = self.buf[at:]
            try: self.s.sendall(back)
            except BrokenPipeError: pass  # this side is shut
        return True

class StaticFile:
    """A file of `n` bytes in the served directory."""
    def __init__(self, n, tag): self.n, self.name = n, f"smoke-{os.getpid()}-{tag}.bin"; self.path = os.path.join(STATIC, self.name); self.url = f"/static/{self.name}"
    def __enter__(self):
        with open(self.path, "wb") as f: f.write(os.urandom(self.n))
        return self
    def __exit__(self, *_): os.remove(self.path)

def h2_updates(tls):
    """A client that reports every frame it reads, on both windows, gets its files whole."""
    if not STATIC: return "skipped"
    with StaticFile(20 << 20, "upd") as f:
        for n, window in ((4, 4 << 20), (1, 1 << 30), (1, 65535), (3, 50000)):
            c = H2Peer(tls, window, 1 << 30); c.each = window < 1 << 30; ids = [1 + 2 * i for i in range(n)]
            for i in ids: c.ask(i, f.url)
            assert c.run(lambda: c.ended >= set(ids), 20), (n, c.goaway, c.got); assert all(c.got[i] == f.n for i in ids)
            assert c.frames < n * f.n / 4096, f"{c.frames} frames"  # not ground down to crumbs
            c.s.sendall((c.credit(0, 1) + c.credit(1, 1)) * 3000); c.ask(101, "/baseline2?a=1&b=2")
            assert c.run(lambda: 101 in c.ended), c.goaway

def h2_stalled(tls):
    """Files nobody reads hold up nothing else, cost little, and go on when there is credit."""
    if not STATIC: return "skipped"
    before = rss() if PID else 0
    with StaticFile(6 << 20, "stall") as f, StaticFile(1, "one") as one:
        c = H2Peer(tls, 1000, 1 << 30); ids = [1 + 2 * i for i in range(200)]
        for i in ids: c.ask(i, f.url)
        assert c.run(lambda: all(c.got.get(i) == 1000 for i in ids)), len(c.got)
        c.ask(1001, one.url); c.ask(1003, one.url, b"HEAD"); c.ask(1005, f.url, b"HEAD")
        assert c.run(lambda: c.ended >= {1001, 1003, 1005}, 2), sorted(c.ended)
        if PID: grew = rss() - before; assert grew < 60, f"{grew} MB"
        c.s.sendall(c.credit(1, 1 << 25)); assert c.run(lambda: 1 in c.ended) and c.got[1] == f.n, c.got[1]

def h2_full(tls):
    """Answers that fill the queue neither lose the rest of a file nor pile up without limit."""
    if not STATIC: return "skipped"
    before = rss() if PID else 0; body = b"z" * (30 << 20)
    with StaticFile(12 << 20, "full") as f:
        c = H2Peer(tls, 0, 1 << 30); c.each = False; c.s.settimeout(20); c.ask(1, f.url); assert c.run(lambda: 1 in c.head)
        def feed(st):  # the server's own windows limit an upload, so read and send together
            head = hp(b":method", b"POST") + hp(b":scheme", b"http") + hp(b":path", b"/echo") + hp(b":authority", b"x")
            c.s.sendall(c.frame(1, 4, st, head)); sent = 0; win = [65535, feed.conn]; buf = b""
            while sent < len(body):
                n = min(16384, win[0], win[1], len(body) - sent)
                if n > 0: c.s.sendall(c.frame(0, int(sent + n == len(body)), st, body[sent:sent + n])); sent += n; win[0] -= n; win[1] -= n; continue
                buf += c.s.recv(1 << 16)
                while len(buf) >= 9 and len(buf) >= 9 + int.from_bytes(buf[:3], "big"):
                    l = int.from_bytes(buf[:3], "big"); sid = int.from_bytes(buf[5:9], "big"); p = buf[9:9 + l]
                    if buf[3] == 8: win[0 if sid else 1] += int.from_bytes(p, "big") if sid in (0, st) else 0
                    if buf[3] == 3: c.reset[sid] = int.from_bytes(p, "big")
                    if buf[3] == 1: c.head.add(sid)
                    buf = buf[9 + l:]
            feed.conn = win[1]; c.buf += buf
        feed.conn = 1 << 20
        for st in range(3, 17, 2): feed(st)
        c.ask(21, "/baseline2?a=1&b=2"); c.run(lambda: 21 in c.reset, 2)
        assert 7 in c.reset and set(c.reset.values()) == {7} or 21 in c.reset, c.reset  # REFUSED_STREAM
        if PID: grew = rss() - before; assert grew < 260, f"{grew} MB"
        for _ in range(60): c.s.sendall(c.credit(1, 300000))
        assert c.run(lambda: 1 in c.ended, 5) and c.got[1] == f.n, (c.got.get(1), c.reset)
    return f"+{rss() - before} MB" if PID else ""

def h2_half_closed():
    c = H2Peer(); c.ask(1, "/delay/150"); time.sleep(.03); c.s.shutdown(socket.SHUT_WR)
    assert c.run(lambda: 1 in c.ended, 2), "delayed answer lost"

def close_whole():
    """Over TLS an answer that ends the connection arrives whole though the client says goodbye half way."""
    if not STATIC: return "skipped"
    with StaticFile(6_000_000, "bye") as f:
        i, o = ssl.MemoryBIO(), ssl.MemoryBIO(); c = CTX.wrap_bio(i, o, server_hostname="x"); s = socket.create_connection((HOST, H1S), 10)
        while True:
            try: c.do_handshake(); s.sendall(o.read()); break
            except ssl.SSLWantReadError: s.sendall(o.read()); i.write(s.recv(65536))
        c.write(f"GET {f.url} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode()); s.sendall(o.read()); got = 0; said = False
        while d := s.recv(65536):
            got += len(d); time.sleep(.0005)
            if got > 3_000_000 and not said:
                said = True
                try: c.unwrap()
                except ssl.SSLError: pass
                s.sendall(o.read())
        assert got > f.n, got

def reset_burst():
    """Connections reset before they are accepted do not stop the others."""
    for _ in range(200):
        s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)); s.connect((HOST, H1)); s.close()
    t = time.time(); assert ask(False, "/baseline11?a=1&b=2")[2] == b"3"; took = time.time() - t; assert took < .3, took

def crowd():
    """Many clients that speak at once, again and again: more than io_uring has receive buffers for."""
    held = [dial(False) for _ in range(400)]; time.sleep(1.2)  # past a sweep, which changes how many are in use
    for i in range(12):
        for s in held: s.sendall(b"GET /delay/20 HTTP/1.1\r\nHost: x\r\n\r\n" if i % 2 else GET)
        for s in held: assert Reader(s).response()[0] == 200, i
    for s in held: s.close()

def unreadable(tls):
    """A sibling that cannot be read does not hide the file; a file that cannot is missing for HEAD too."""
    if not STATIC or os.geteuid() == 0: return "skipped"
    with StaticFile(100, "perm") as f:
        with open(f.path + ".gz", "wb") as g: g.write(gzip.compress(b"x"))
        try:
            os.chmod(f.path + ".gz", 0); st, h, b = ask(tls, f.url, "Accept-Encoding: gzip"); assert (st, len(b)) == (200, 100) and b"content-encoding" not in h, (st, h)
            os.chmod(f.path, 0)
            for m in ("GET", "HEAD"):
                s = dial(tls); s.sendall(f"{m} {f.url} HTTP/1.1\r\nHost: x\r\n\r\n".encode()); assert b" 404 " in s.recv(4096).split(b"\r\n")[0], m
        finally: os.remove(f.path + ".gz")

failed = 0
CASES = [(f"{f.__name__}{' tls' if t else ''}", f, (t,)) for f in (basics, split, pipeline, delayed_in_order, big_echo, refuses, slow_chunked, json_routes, files, half_closed, framing, greedy, curl_h2, h2_updates, h2_stalled, h2_full, unreadable) for t in (False, True)]
for name, f, a in CASES + [("never_early", never_early, ()), ("big_files", big_files, ()), ("tls_edges", tls_edges, ()), ("h2_half_closed", h2_half_closed, ()), ("close_whole", close_whole, ()), ("reset_burst", reset_burst, ()), ("crowd", crowd, ()), ("websocket", websocket, ())]:
    try: note = f(*a) or ""; print("pass", name, note)
    except Exception as e: failed += 1; print("FAIL", name, type(e).__name__, str(e)[:300])
print("failed:", failed); sys.exit(failed > 0)
