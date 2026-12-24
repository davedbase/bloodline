#!/usr/bin/env bash
# Compares server images under HttpArena's load generator, one at a time, rounds interleaved.
# Usage: bench/compare.sh "bl-next bl-ntex" "baseline limited-conn" [rounds] [seconds]
# Profiles: baseline limited-conn async json json-comp json-tls echo-ws echo-ws-pipeline echo-ws-limited
# h2 h2c static-h2 json-h2c, each with the arena's own requests. `json` wants scripts/json_bodies.py --ensure run.
# Laptop numbers: good for A/B on this machine, not comparable with http-arena.com.
set -euo pipefail
SERVERS=${1:-"bl-next bl-ntex bl-cinatra"}
PROFILES=${2:-"baseline limited-conn echo-ws"}
ROUNDS=${3:-2}
SECS=${4:-3}
REQ=${ARENA_REQUESTS:-${ARENA:-/tmp/arena-src}/requests}
CERTS=${CERTS:-$REQ/../certs}
SRV_CPUS=${SRV_CPUS:-0-3}
# Leave out CPUs the kernel isolates (/sys/devices/system/cpu/isolated; OrbStack's last one is): threads
# that start on one are never moved off it, and a load generator stuck there makes the server look slow.
GEN_CPUS=${GEN_CPUS:-4-8}
GEN_THREADS=${GEN_THREADS:-5}
NAME=bl-bench-$$
DATA=bl-bench-data-$$
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true; docker volume rm "$DATA" >/dev/null 2>&1 || true' EXIT
# A volume rather than a bind mount: on a Mac every look at a shared file costs a trip to the host,
# which the arena's Linux machine does not make.
docker volume create "$DATA" >/dev/null
COPYFILE_DISABLE=1 tar --no-xattrs -C "$REQ/../data" -cf - dataset.json static | docker run --rm -i -v "$DATA:/data" debian:trixie-slim tar -C /data -xf -
U=http://127.0.0.1:8080
MIX=/r/get.raw,/r/post_cl.raw,/r/post_chunked.raw
for round in $(seq "$ROUNDS"); do for p in $PROFILES; do for s in $SERVERS; do
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" --cpuset-cpus "$SRV_CPUS" --security-opt seccomp=unconfined \
    --ulimit memlock=-1:-1 --ulimit nofile=1048576:1048576 \
    -v "$DATA:/data:ro" \
    -v "$CERTS:/certs:ro" "$s" >/dev/null
  sleep 1
  img=bl-gcannon
  case $p in
    h2)  img=bl-h2load; a=("https://localhost:8443/baseline2?a=1&b=1" -c 256 -m 100) ;;
    h2c) img=bl-h2load; a=("http://localhost:8082/baseline2?a=1&b=1" -c 256 -m 100) ;;
    baseline)         a=("$U" -c 512 --raw "$MIX") ;;
    limited-conn)     a=("$U" -c 512 -r 10 --raw "$MIX") ;;
    static-h2) img=bl-h2load; a=(-i /r/static-h2-uris.txt -H "Accept-Encoding: br;q=1, gzip;q=0.8" -c 256 -m 32) ;;
    json-h2c)  img=bl-h2load; a=(-i /r/json-h2c-uris.txt -p h2c -c 256 -m 32) ;;
    json)             a=("$U" -c 512 -r 25 --raw-dir /r/json --seed 1) ;;
    json-comp)        a=("$U" -c 512 -r 25 --raw /r/json-gzip-25.raw,/r/json-gzip-40.raw,/r/json-gzip-50.raw) ;;
    json-tls)  img=bl-wrk; a=(-c 512 -s /r/json-tls-rotate.lua https://localhost:8081) ;;
    echo-ws-limited)  a=("$U/ws" -c 512 --ws -r 10) ;;
    async)            a=("$U" -c 4096 --raw /r/async-delay.raw) ;;
    echo-ws)          a=("$U/ws" -c 512 --ws) ;;
    echo-ws-pipeline) a=("$U/ws" -c 512 --ws -p 16) ;;
    *) echo "unknown profile $p" >&2; exit 2 ;;
  esac
  c0=$(docker exec "$NAME" cat /sys/fs/cgroup/cpu.stat | awk '/^usage_usec/{print $2}')
  j=$(docker run --rm --network "container:$NAME" --cpuset-cpus "$GEN_CPUS" --security-opt seccomp=unconfined \
    --ulimit memlock=-1:-1 --ulimit nofile=1048576:1048576 -v "$REQ:/r:ro" $img "${a[@]}" -t "$GEN_THREADS" \
    $([ $img = bl-h2load ] && echo "-D $SECS" || { [ $img = bl-wrk ] && echo "-d ${SECS}s" || echo "-d ${SECS}s --json"; }) 2>&1 || true)
  c1=$(docker exec "$NAME" cat /sys/fs/cgroup/cpu.stat | awk '/^usage_usec/{print $2}')
  python3 -I -c '
import sys,json
r,p,s,c,raw=sys.argv[1:]
if p.startswith("h2") or p in ("static-h2","json-h2c","json-tls"):
    keep=[l.strip() for l in raw.splitlines() if l.strip().startswith(("finished","status codes","requests:","Requests/sec","Non-2xx","Socket errors"))]
    print(f"round={r} {p:17} {s:12} cpu_s={int(c)/1e6:.2f}", " | ".join(keep) or raw[-300:]); sys.exit()
try: d=json.loads(raw)
except Exception: print(r,p,s,"NO RESULT",raw[:300]); sys.exit()
print(f"round={r} {p:17} {s:12} cpu_s={int(c)/1e6:.2f}", "rps={:,.0f}".format(d["requests"]/d["elapsed_sec"]), json.dumps({k:v for k,v in d.items() if k not in ("version","target","mode","connections","threads","pipeline_depth","duration_sec","elapsed_sec","requests","tpl","histogram")})[:380])' "$round" "$p" "$s" "$((c1-c0))" "$j"
done; done; done
