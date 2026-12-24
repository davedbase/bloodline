#!/usr/bin/env python3
"""What a protocol asks for in `opened`: greeter.py <binary built from greeter.main>, with CERTS set."""
import os, socket, ssl, subprocess, sys, tempfile, time

CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE
WANT = b"mine banner\nwoke\ngot hello\n"

def read(recv, n):
    b = b""
    while len(b) < n:
        d = recv()
        if not d: break
        b += d
    return b

def plain(hello=b"hello\n"):
    s = socket.create_connection(("127.0.0.1", 3020), 5); s.sendall(hello)
    return s, lambda: s.recv(4096)

def tls(hello=b"hello\n"):
    """Sends the first data in one piece with the end of the handshake, so that they are read together."""
    s = socket.create_connection(("127.0.0.1", 3021), 5); i, o = ssl.MemoryBIO(), ssl.MemoryBIO(); t = CTX.wrap_bio(i, o)
    while True:
        try: t.do_handshake(); break
        except ssl.SSLWantReadError: s.sendall(o.read()); i.write(s.recv(65536))
    t.write(hello); s.sendall(o.read())
    def recv():
        while True:
            try: return t.read(4096)
            except ssl.SSLWantReadError:
                d = s.recv(65536)
                if not d: return b""
                i.write(d)
    return s, recv

failed = 0
with tempfile.NamedTemporaryFile() as f:
    f.write(b"banner\n"); f.flush()
    p = subprocess.Popen([sys.argv[1]], env={**os.environ, "BANNER": f.name}); time.sleep(.5)
    try:
        for dial in (plain, tls):
            try:
                quiet = [dial(b"hello\n") for _ in range(3)]  # several at once: none may get another's file
                t = time.time()
                for s, recv in quiet:
                    got = read(recv, len(WANT)); assert got == WANT, got
                assert time.time() - t > .25, "the wait was cut short"
                print("pass", dial.__name__)
            except Exception as e: failed += 1; print("FAIL", dial.__name__, type(e).__name__, str(e)[:300])
    finally: p.kill()
print("failed:", failed); sys.exit(failed > 0)
