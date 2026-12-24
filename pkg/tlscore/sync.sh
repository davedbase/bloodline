#!/bin/bash
# Rebuilds this folder's copy of Blood's own `tls` package: pkg/tlscore/sync.sh <Blood checkout>.
# It takes the non-test files at TAG, renames the namespace so both can be linked, and makes the one
# change described in README.md. Fails if that change no longer applies.
set -euo pipefail
TAG=v0.0.21; SRC=$1; OUT=$(cd "$(dirname "$0")" && pwd)
git -C "$SRC" rev-parse -q --verify "refs/tags/$TAG" >/dev/null || git -C "$SRC" fetch -q --depth 1 origin "refs/tags/$TAG:refs/tags/$TAG"
find "$OUT" -name '*.blood' ! -name package.blood ! -name '*_tests.blood' -delete
git -C "$SRC" ls-tree -r --name-only $TAG pkg/tls | grep '\.blood$' | grep -vE '_tests\.blood$|^pkg/tls/io/|/package\.blood$' | while read -r f; do
    to=$OUT/${f#pkg/tls/}; mkdir -p "$(dirname "$to")"
    git -C "$SRC" show "$TAG:$f" | sed -E 's/^namespace tls(;?)$/namespace bloodline.tlscore\1/; s/(^|[^A-Za-z0-9_."])tls\.([A-Za-z])/\1bloodline.tlscore.\2/g' > "$to"
done
git -C "$SRC" show "$TAG:LICENSE" > "$OUT/LICENSE"
python3 - "$OUT/server_config.blood" <<'P'
import sys
p = sys.argv[1]; s = open(p).read()
old = "    if x509_leaf_policy(child) is .Some(fault) {"
assert s.count(old) == 1, "the certificate rule has moved: see README.md"
s = s.replace(old, "    // bloodline: a server may present its own self-signed certificate, though it says cA.\n    let alone = chain.len() == 1 && x509_self_issued(child, chain[0].view_of())\n    if !alone && x509_leaf_policy(child) is .Some(fault) {")
open(p, "w").write(s)
P
