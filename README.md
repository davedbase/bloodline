<div align="center">

<img src="docs/header.png" alt="Bloodline, the http server for Blood: GET / goes into a server on port 8080 and 200 OK comes out. Fast, memory safe, typed effects, minimal." width="100%">

**Composable network services in [Blood](https://blood-lang.org).**

[Benchmarks](#benchmarks) · [Get started](#get-started) · [Guide](#guide) · [Write a protocol](#write-a-protocol) · [Limits](#limits)

</div>

> [!WARNING]
> **Bloodline is experimental, and Blood itself is early pre-alpha.** Neither has been audited. Do not use them in production.

Bloodline serves HTTP/1.1, HTTP/2 and WebSocket, with or without TLS. Protocols are state machines that take bytes and give bytes. They never see a socket, a clock or a file, so they can be nested, tested without a network, and run by any driver.

**Fastest in 12 of 13 [HttpArena](https://www.http-arena.com/) profiles against ntex and cinatra, and within 2% on the other, [measured on a laptop](#benchmarks).**

- **One application, every protocol.** The same routes answer over HTTP/1.1 and HTTP/2.
- **Nothing shared.** Each core has its own listener, event loop and state, so handlers take no locks.
- **No C.** TLS 1.3 included, everything is written in Blood. TLS is a trait, so another provider can take its place.
- **Bounded turns.** A connection gives way after 256 KiB of output, and large files are sent in pieces, so a client that asks for much and reads nothing costs little.
- **Batteries.** Routing, guards, middleware, JSON, forms, gzip, and static files with ETags and pre-compressed siblings.

## Benchmarks

Requests per second against [ntex](https://github.com/ntex-rs/ntex) and [cinatra](https://github.com/qicosmos/cinatra), the leaders on [HttpArena](https://www.http-arena.com/), using their arena entries (cinatra's adapted to build on ARM) and the arena's own requests. Higher is better.

| Profile | | bloodline | ntex | cinatra |
|---|---|--:|--:|--:|
| `baseline` | small GET and POST, HTTP/1.1 | **1.26M** | 1.10M | 1.06M |
| `limited-conn` | the same, 10 requests per connection | **1.01M** | 872k | 844k |
| `json` | parse, rearrange and write JSON | **67.4k** | 37.5k | 65.2k |
| `json-comp` | JSON, gzipped per request | **191k** ¹ | 168k | 160k |
| `json-tls` | JSON over TLS | **518k** | 369k | 413k |
| `async` | 4,096 connections, delayed answers | 310k | 300k | **315k** |
| `echo-ws` | WebSocket echo | **1.38M** | 1.24M | 1.05M |
| `echo-ws-pipeline` | WebSocket echo, 16 at a time | **19.7M** | 18.5M | 10.5M |
| `echo-ws-limited` | 10 messages per connection | **934k** | 876k | 694k |
| `baseline-h2` | small GET, HTTP/2 over TLS | **4.62M** | 4.20M | – |
| `baseline-h2c` | small GET, HTTP/2 without TLS | **4.98M** | 4.64M | – |
| `static-h2` | files, HTTP/2 over TLS | **612k** | 348k | – |
| `json-h2c` | JSON, HTTP/2 without TLS | **1.05M** | 609k | – |

¹ The arena scores this one on size too. Bloodline's answers average 1,489 bytes, against 1,927 for ntex and 1,593 for cinatra, which widens its lead by the arena's formula.

**Protocol compliance**, by the test suites HttpArena uses and scores beside the benchmarks:

| | Suite | Passed |
|---|---|--:|
| HTTP/1.1 | Http11Probe | 170 of 170 ² |
| HTTP/2, with and without TLS | h2spec | 146 of 146 |
| WebSocket | Autobahn, cases 1 to 7, 9 and 10 | 301 of 301 ³ |

² Ten of these are warnings, where bloodline takes the more lenient of two permitted answers. The arena counts them as passed.

³ Four are "non-strict" and three informational, which Autobahn does not count as failures.

**Where bloodline is behind:** `async`, where cinatra is 1.6% faster, and was in every round. Most of each request there is a wait of 10 ms that the profile asks for.

**Where the lead is thin:** `json`, 3% ahead of cinatra. It held in every round, but would not take much to turn.

<details>
<summary>How these were measured, and what they do not show</summary>

- Medians of five 4-second rounds, the servers taking turns, all in one run on 24 December 2026. Bloodline's rounds stayed within 4% of its medians, but for one that was 7% away.
- An Apple M1 Max, in Docker (OrbStack). Each server had 4 CPUs and the load generator 5 others.
- **They do not predict an HttpArena result.** The arena uses a 64-core x86 server, more connections and longer runs. This is a laptop with other programs open, on ARM.
- **cinatra is not at its best here.** Its arena build turns on x86 instructions and a faster TLS library, picotls, and both had to be left out on ARM. Expect it to do better in the arena, on `json-tls` above all.
- Bloodline's speed on x86 has not been measured, and its encryption takes a different path there. An x86 build passes the same compliance suites under emulation, which has no `io_uring`: that has only been tested on ARM.
- All three servers were allowed `io_uring`, as the arena allows it.
- On the small HTTP/2 profiles the server had CPU to spare, so the load generator may have been the limit.
- Run them yourself with `bench/compare.sh`: see [Checks](#checks).

</details>

## Get started

You need [Blood 0.0.21](https://github.com/anomalyco/blood#get-started), and nothing else.

```sh
blood check
blood test
blood build hello.main -o build/hello && ./build/hello
```

```sh
curl localhost:3000/hello/ada                            # HTTP/1.1
curl --http2-prior-knowledge localhost:3001/hello/ada    # HTTP/2
```

| Example | Shows |
|---|---|
| [`examples/hello`](examples/hello/main.blood) | routes, a guard, JSON, static files and gzip, on HTTP/1.1 and HTTP/2 |
| [`examples/notes`](examples/notes/main.blood) | TLS, a JSON or form body, a middleware, and WebSocket beside HTTP |
| [`examples/kv`](examples/kv/kv.blood) | a protocol of its own: a key-value store that speaks lines, with tests |

To try `notes`, make a certificate first:

```sh
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj /CN=localhost -keyout server.key -out server.crt
blood build notes.main -o build/notes && ./build/notes

curl -k https://localhost:3444/notes -H 'x-api-key: let-me-in' --json '{"text":"over HTTP/2"}'
curl -k https://localhost:3444/notes/1
```

### In your own project

Until there is a published release, add this repository's packages to your `workspace.blood` and depend on them:

```blood
deps: [
    Dep { name: "bloodline", caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
    Dep { name: "bloodline.tls", caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
]
```

A program without TLS needs only the first, as `examples/kv` does.

## How it fits together

```text
 socket ── driver ──────────────── protocol ─────────── application
           io_uring, epoll         Http1, Http2,        With<Gzip, Router<Site>>
           or kqueue, timers       WebSocket, ByPort,   or anything else
           files, TLS              or your own          that is an App
```

- The **driver** owns everything that touches the machine. There is one per worker, on its own `SO_REUSEPORT` listeners. On Linux it uses `io_uring` where the kernel offers it and epoll where not, and elsewhere kqueue. Protocols cannot tell.
- A **protocol** turns bytes into requests and replies into bytes. A worker has one value of it for all its connections, told apart by a small slot number.
- An **application** answers requests, and cannot tell which protocol carried them.

The type passed to `serve` is the whole assembly, so the compiler sees through every layer and nothing is looked up at run time but the route.

## Guide

### Handlers and routes

An application is a `Site`: a state, one per worker, and a table of routes. A handler gets the state, the request and the reply to fill in.

```blood
@derive(std.Json)
pub struct Greeting { pub hello: str, pub visits: u64 }

pub struct Hello { priv visits: u64 }

priv fn greet(mut s: Hello, req: bloodline.web.Request, mut reply: bloodline.web.Reply) {
    s.visits += 1
    let name = std.bytes.to_str(req.path_param("name") ?? b"") ?? "stranger"
    reply.json(Greeting { hello: name, visits: s.visits })
}

impl bloodline.web.Site for Hello {
    fn boot(_b: bloodline.Boot) -> Hello fails { bloodline.BootError } { Hello { visits: 0 } }
    fn call(mut s: Hello, run: fn(mut Hello, bloodline.web.Request, mut bloodline.web.Reply), req: bloodline.web.Request, mut reply: bloodline.web.Reply) { run(mut s, req, mut reply) }
    fn routes() -> Vec<bloodline.web.Route<Hello>> {
        [bloodline.web.Route { method: "GET", pattern: "/hello/{name}", run: greet }]
    }
}
```

`call` is always that one line. Blood can only prove that a handler keeps nothing borrowed from the request where it knows the state's type.

In a pattern, `{name}` matches one segment and a final `{name*}` matches the rest. Literal patterns win. `HEAD` falls back to `GET`, and a known path with another method answers 405 with `Allow`. Clashing or malformed routes stop the server at start.

| Read from a request | |
|---|---|
| `req.path_param("id")` | what `{id}` matched, not percent-decoded |
| `req.query_param(b"page")` | a query parameter, not percent-decoded |
| `req.header(b"accept")` | a header, by its lower-case name |
| `req.body`, `req.json()`, `req.form("field")` | the whole body, as bytes, JSON or a form field |

| Put in a reply | |
|---|---|
| `reply.body`, `reply.status`, `reply.content_type` | set directly |
| `reply.json(value)` | any type with `@derive(std.Json)` |
| `reply.document(doc)` | a `bloodline.json.Document` |
| `reply.header("cache-control", b"no-store")` | fails rather than let a value end its line |
| `reply.file(req, "public", path)` | a static file, never from outside the directory |
| `reply.fail(404)` | a status with its reason |
| `reply.delay_ms = 50` | answer later, never sooner than asked, without holding up a thread |

A handler that reads a body and answers 201:

```blood
priv fn add(mut s: Notes, req: bloodline.web.Request, mut reply: bloodline.web.Reply) {
    let doc = req.json() catch { std.json.Bad { .. } => return reply.fail(400) }
    let text = ""
    if doc.get_view("text") is .Some(v) { text = v.as_str() ?? "" }
    if text.is_empty() { return reply.fail(422) }
    let note = Note { id: s.notes.len() + 1, text }
    reply.status = 201
    reply.header("location", "/notes/${note.id}") ?? ()
    reply.json(note)
    s.notes.push(move note)
}
```

To take JSON apart and send it back, keep a `bloodline.json.Document` in the state. It copies what it parses and reuses its memory for the next request, which makes it faster than `req.json()`:

```blood
priv fn backwards(mut s: Lists, req: bloodline.web.Request, mut reply: bloodline.web.Reply) {
    s.doc.parse(req.body) catch { bloodline.json.Malformed { .. } => return reply.fail(400) }
    let list = s.doc.root()
    if !(list.kind() is .List) { return reply.fail(422) }
    s.doc.reverse(list, 0, list.len())
    reply.document(s.doc)
}
```

It refuses nesting deeper than 128 and numbers too large for an `f64`. To write JSON piece by piece, take `reply.json_writer()` and hand it to `reply.send_json`.

**State is per worker and per port.** Workers share nothing, and `ByPort` boots an application for each side, so a counter kept in a `Site` counts one port on one core. That suits caches and parsed data. Keep what must be shared somewhere else.

### Static files

`reply.file(req, root, path)` serves a file without letting `path` leave `root`:

- `..`, empty segments, backslashes and broken escapes are answered 404. Symbolic links inside `root` are followed.
- `name.br` and `name.gz` beside `name` are sent to clients that accept them, with the original's content type.
- Every answer has an `ETag`, and `If-None-Match` is answered 304.
- A sibling that cannot be read is passed over. A file that exists but cannot be opened for want of descriptors is answered 503, not 404.
- The disk is checked for every request, so a replaced file is served at once.
- Files up to 1 MiB are kept in memory, within `files_max` per worker. Larger ones are read 256 KiB at a time as the client takes them.

### Guards and middleware

A guard runs before one route's handler, and ends the request by calling `reply.fail` or `reply.stop`:

```blood
bloodline.web.Route { method: "GET", pattern: "/members/{name}", run: greet, guards: [members_only] }
```

A `Middleware` wraps a whole application, with `before` and `after`. They nest as types:

```blood
bloodline.web.With<bloodline.web.Gzip, bloodline.web.Router<Hello>>
```

One that adds headers to every answer, including errors and refusals by a guard:

```blood
pub struct Hardened {}

impl bloodline.web.Middleware for Hardened {
    fn boot(_b: bloodline.Boot) -> Hardened fails { bloodline.BootError } { Hardened {} }
    fn before(mut _m: Hardened, _req: bloodline.web.Request, mut _reply: bloodline.web.Reply) -> bool { true }
    fn after(mut _m: Hardened, _req: bloodline.web.Request, mut reply: bloodline.web.Reply) {
        reply.header("x-content-type-options", b"nosniff") ?? ()
    }
}
```

Return `false` from `before` to answer without running the application. `after` still runs. It runs before a static file is looked up, so it sees 200 for one that turns out to be missing.

`Gzip` reads its level from the `gzip.level` value. Leave it off routes that echo a secret next to text an attacker chooses (BREACH).

### Ports and TLS

`ByPort` gives the first listener to one protocol and the rest to another. Nest it for more ports.

```blood
let cfg = bloodline.ServeConfig {
    listeners: [bloodline.Listen { port: 8080 }, bloodline.Listen { port: 8443, tls: true }]
    cert_pem, key_pem, values: Map.new()
}
bloodline.serve<bloodline.ByPort<bloodline.h1.Http1<App, bloodline.h1.NoUpgrade>, bloodline.h2.Http2<App>>, bloodline.tls.Tls13>(workers, cfg, stop)?
```

The last type is the TLS provider: `bloodline.tls.Tls13`, or `bloodline.NoTls` for a program without TLS. `Tls13` is Blood's own TLS library. It speaks TLS 1.3 only, so clients limited to 1.2 are refused, and it does not resume sessions, so every connection makes a full handshake. To bring another provider, implement `bloodline.Crypt`.

`cert_pem` takes a chain, server first, and `key_pem` an unencrypted RSA, P-256, P-384 or Ed25519 key. A self-signed certificate works when it is alone in its chain. P-256 makes handshakes far cheaper than RSA.

`values` carries settings and data to every worker. Handlers do no I/O, so read what they need in `main` and pass it here.

### Settings

| `ServeConfig` | Default | |
|---|---|---|
| `listeners` | | ports, each with or without `tls` |
| `addr` | `0.0.0.0` | address to listen on |
| `cert_pem`, `key_pem` | | certificate chain and key, for listeners with `tls` |
| `values` | | settings and data for every worker |
| `idle_ms` | 60000 | close a connection that neither sends nor takes anything for this long |
| `files_max` | 64 MiB | file contents each worker keeps |
| `read_max` | 64 KiB | most read from a connection in one go |
| `parked_max` | 256 KiB | most input held while an answer waits on a timer |
| `backlog` | 4096 | connections the kernel queues |
| `ring` | `true` | use `io_uring` where there is one |

### Testing an application

A protocol needs no network, so a test can hand it a request as bytes and look at the answer:

```blood
priv fn talk(wire: str) -> str fails { bloodline.BootError } {
    let h: bloodline.h1.Http1<bloodline.web.Router<Hello>, bloodline.h1.NoUpgrade> = bloodline.h1.Http1.boot(bloodline.Boot { worker: 0, seed: [0; 32], values: Map.new() })?
    let out = bloodline.Out.new()
    h.opened(0, 0, mut out)
    let _ = h.received(0, wire, mut out)
    out.tx.to_str() ?? ""
}

test "a visitor is greeted by name, and counted" {
    let one = "GET /hello/ada HTTP/1.1\r\nhost: x\r\n\r\n"
    let got = talk("$one$one")?
    assert got.starts_with("HTTP/1.1 200")
    assert got.ends_with("{\"hello\":\"ada\",\"visits\":2}")
}
```

This one is in [`examples/hello`](examples/hello/hello_tests.blood). `blood test` runs it with the rest.

### Docker

The [`Dockerfile`](Dockerfile) builds the HttpArena server into a small Debian image, and is a pattern for your own.

```sh
docker build -t bloodline .
docker run --rm --ulimit nofile=1048576:1048576 -p 8080:8080 -e WORKERS=4 bloodline
curl 'localhost:8080/baseline11?a=13&b=42'    # 55
```

Each connection takes a descriptor, so raise `nofile` to suit. When they run out, new connections wait in the kernel's queue and the open ones carry on.

Docker's default seccomp profile blocks `io_uring`, so there the server uses epoll. `--security-opt seccomp=unconfined` allows it, but lifts every other restriction of that profile too. A profile of your own that adds only the `io_uring` calls is the safer way. On an ARM laptop the ring gained a few percent on small answers and cost about as much on large JSON bodies, and with several thousand connections per worker epoll was faster, so measure before you go out of your way for it.

### WebSocket

Implement `bloodline.ws.Messages`, and use `bloodline.ws.WebSocket<Yours>` in place of `NoUpgrade`:

```blood
pub struct Echo {}

impl bloodline.ws.Messages for Echo {
    fn boot(_b: bloodline.Boot) -> Echo fails { bloodline.BootError } { Echo {} }
    fn wants(_m: Echo, path: [u8]) -> bool { path.eq(b"/echo") }
    fn message(mut _m: Echo, _slot: u64, opcode: u8, payload: [u8], mut tx: std.bytes.Bytes) {
        bloodline.ws.push_frame(mut tx, opcode, payload)
    }
    fn closed(mut _m: Echo, _slot: u64) {}
}
```

Fragments are joined, text is checked to be UTF-8, and pings and closes are answered for you. A message can only be answered on its own connection: there is no broadcast yet.

## Write a protocol

Everything above is built on one trait, and MQTT, gRPC or your own protocol would be too:

```blood
pub trait Protocol {
    fn boot(b: Boot) -> Self fails { BootError }
    fn alpn(port: u64) -> Vec<str>
    fn opened(mut p: Self, slot: u64, port: u64, mut out: Out)
    fn received(mut p: Self, slot: u64, rx: [u8], mut out: Out) -> u64
    fn loaded(mut p: Self, slot: u64, file: File, mut out: Out)
    fn woke(mut p: Self, slot: u64, tag: u64, mut out: Out)
    fn closed(mut p: Self, slot: u64)
    fn stop(move p: Self)
}
```

`received` returns how many bytes it used, and is offered the rest again later. Through `Out` a protocol sends bytes, starts timers, asks for files and closes. [`core/protocol.blood`](pkg/bloodline/core/protocol.blood) documents the contract, and [`core/by_port_tests.blood`](pkg/bloodline/core/by_port_tests.blood) drives a small protocol without a network.

[`examples/kv`](examples/kv/kv.blood) is a complete one, in under 60 lines:

```console
$ printf 'SET colour red\nGET colour\nWAIT 100\nGET nothing\nQUIT\n' | nc localhost 3010
HELLO
OK
red
OK
(none)
BYE
```

The heart of it takes whole lines, and leaves an unfinished one for next time:

```blood
fn received(mut kv: Kv, _slot: u64, rx: [u8], mut out: bloodline.Out) -> u64 {
    let at: u64 = 0
    while !out.hold && !out.close && out.tx.len() < bloodline.TURN_MAX {
        let end = rx.find_byte(at, rx.len(), '\n')
        if end == rx.len() {
            if end - at > LINE_MAX { out.close = true }
            break
        }
        answer(mut kv, rx[at..end], mut out)
        at = end + 1
    }
    at
}
```

With no I/O in it, its tests can try every way a network might cut the input:

```blood
test "a conversation reads the same wherever the network cuts it" {
    let wire: [u8] = b"SET a 1\nGET a\nDEL a\nGET a\nWHAT\n"
    for cut in 0..wire.len() { assert talk(wire, cut)? == "OK\n1\nOK\n(none)\nERR\n" }
}
```

Three rules keep a protocol well behaved:

1. Stop consuming when `out.tx` holds `TURN_MAX`, or after asking for a file. The rest is offered again.
2. Limit what you leave unconsumed. The driver keeps it, however long it gets.
3. Set `out.hold` when an answer waits on a timer and later input must not overtake it.

Give the listener `tls: true` and it runs over TLS unchanged, offering the names `alpn` returns.

## Checks

| | |
|---|---|
| `blood check` and `blood test` | types, ownership and unit tests |
| `python3 bench/smoke.py` | end-to-end checks against a running server |
| `python3 bench/limits.py <binary>` | running out of descriptors, and downloads longer than the idle limit |
| `python3 bench/greeter.py <binary>` | what a protocol may ask for as a connection opens; build `greeter.main` for it |
| `bench/conform.sh <image>` | h2spec and Autobahn, on epoll, or on `io_uring` with `RING=1`. Http11Probe runs from an HttpArena checkout, with `scripts/spec.sh` |
| `bench/compare.sh "<images>" "<profiles>"` | the benchmarks above |

The last two need Docker and a checkout of [HttpArena](https://github.com/http-arena/HttpArena) at `$ARENA` or `/tmp/arena-src`.

## Limits

- Request bodies arrive whole, up to 32 MiB. There is no streaming of request bodies yet.
- An HTTP/2 connection holds at most 32 MiB of answers its client has not taken, and as much again set aside. Requests beyond that are refused with `REFUSED_STREAM`, which tells the client it may retry. Files do not count while they wait: each is read as the client makes room for it.
- Handlers cannot do I/O. Data comes from `values`, from files through `reply.file`, or from the request.
- TLS is 1.3 only, without session resumption or client certificates. The library behind it is unaudited.
- There is no HTTP/3, gRPC, MQTT or Brotli compression yet. Pre-compressed `.br` files are served.
- A file replaced while it is being sent ends that download early, rather than mixing two versions.

## Repository

| | |
|---|---|
| [`pkg/bloodline`](pkg/bloodline) | the framework |
| [`pkg/tls13`](pkg/tls13) | the TLS 1.3 provider |
| [`pkg/tlscore`](pkg/tlscore) | a copy of Blood's TLS library, with one rule relaxed |
| [`arena`](arena) | the HttpArena entry |
| [`examples`](examples) | three programs to start from |
| [`bench`](bench) | checks and benchmarks |

## License

[MIT](LICENSE). [`pkg/tlscore`](pkg/tlscore) comes from Blood and keeps [its own MIT license](pkg/tlscore/LICENSE).
