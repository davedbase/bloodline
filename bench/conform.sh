#!/bin/bash
# Conformance suites side by side against a server image: bench/conform.sh <image>. Needs an HttpArena checkout.
# Docker blocks io_uring by default, so this tests the epoll loop; RING=1 allows it, and tests that one.
set -u; ARENA=${ARENA:-/tmp/arena-src}; IMG=$1; N=bl-spec-$$; O=$(mktemp -d /tmp/bl-conf.XXXX); trap 'docker rm -f $N >/dev/null' EXIT
docker run -d --name $N ${RING:+--security-opt seccomp=unconfined --ulimit memlock=-1:-1} -v $ARENA/certs:/certs:ro -v $ARENA/data/dataset.json:/data/dataset.json:ro -v $ARENA/data/static:/data/static:ro -e WORKERS=3 $IMG >/dev/null; sleep 1
# h2spec skips a flow-control test when the answer is shorter than 5 bytes, as most of the benchmark's are.
P="/spec"
docker run --rm --network container:$N summerwind/h2spec -h 127.0.0.1 -p 8082 -P "$P" > $O/h2c.log 2>&1 & 
docker run --rm --network container:$N summerwind/h2spec -h 127.0.0.1 -p 8443 -t -k -P "$P" > $O/h2s.log 2>&1 &
i=0; for c in '"1.*","2.*","3.*","4.*","5.*","6.*","7.*","10.*"' '"9.1.*","9.2.*","9.5.*","9.6.*"' '"9.3.*","9.4.*","9.7.*","9.8.*"'; do i=$((i+1))
 echo "{\"outdir\":\"/ab/ws$i\",\"servers\":[{\"agent\":\"b\",\"url\":\"ws://127.0.0.1:8080/ws\"}],\"cases\":[$c],\"exclude-cases\":[],\"exclude-agent-cases\":{}}" > $O/$i.json
 docker run --rm --network container:$N -v $O:/ab crossbario/autobahn-testsuite wstest -m fuzzingclient -s /ab/$i.json > $O/ws$i.log 2>&1 &
done
wait
for f in h2c h2s; do echo "$f: $(grep -E '^[0-9]+ tests' $O/$f.log)"; grep -hoE '× .*' $O/$f.log | sort -u; done
python3 -I - $O <<'P'
import json,collections,sys
a={}
for i in 1,2,3: a.update(json.load(open(f"{sys.argv[1]}/ws{i}/index.json"))["b"])
print("autobahn",len(a),dict(collections.Counter(v["behavior"] for v in a.values())),"close",dict(collections.Counter(v["behaviorClose"] for v in a.values())))
P
docker inspect -f 'server: {{.State.Status}}' $N
