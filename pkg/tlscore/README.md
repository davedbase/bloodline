# bloodline.tlscore

A copy of [Blood's `tls` package](https://github.com/anomalyco/blood/tree/v0.0.21/pkg/tls) at v0.0.21, MIT licensed (see `LICENSE`), with one change.

Blood's server refuses to present a certificate that says it is a CA. Most self-signed certificates do, because `openssl req -x509` makes them that way, and HttpArena's is one. The copy lets a server present its own certificate if it is self-signed and alone in its chain. How a client checks a server is untouched.

`sync.sh <Blood checkout>` rebuilds the copy. When Blood accepts such certificates, delete this folder and depend on `tls`.

Blood's warning applies here too: **early pre-alpha, unaudited, not for production.**
