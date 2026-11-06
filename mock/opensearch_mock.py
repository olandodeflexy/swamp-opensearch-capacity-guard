"""Mock OpenSearch endpoints for the indexer capacity guard.

Plays one made-up cluster in three states: too many shards for its memory,
the same shards with twice the memory, and the same memory with fewer
shards. Only the fields the guard reads are filled in.

Usage: python3 mock/opensearch_mock.py --scenario overloaded [--port 9200]
Requires basic auth admin / $MOCK_OPENSEARCH_PASSWORD (default "changeme").
"""

import argparse
import base64
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GIB = 1024 ** 3

SCENARIOS = {
    # Five shards and a copy of each, every day for three months: 4 GiB heaps
    # are nearly full, and the parent breakers are refusing requests.
    "overloaded": {
        "heap_gib": 4,
        "nodes": [(97, 93, 1_240), (89, 84, 1_198), (91, 86, 1_215)],
        "health": {"status": "yellow", "active_primary_shards": 455,
                   "active_shards": 900, "unassigned_shards": 10},
    },
    # Twice the heap. The same data now fills about half of it, the restart
    # set the breaker counters back to zero, and the shards are unchanged.
    "more-memory": {
        "heap_gib": 8,
        "nodes": [(58, 46, 0), (61, 42, 0), (55, 43, 0)],
        "health": {"status": "yellow", "active_primary_shards": 455,
                   "active_shards": 900, "unassigned_shards": 10},
    },
    # One shard and one copy a day.
    "fewer-shards": {
        "heap_gib": 8,
        "nodes": [(34, 14, 0), (37, 13, 0), (31, 14, 0)],
        "health": {"status": "green", "active_primary_shards": 90,
                   "active_shards": 180, "unassigned_shards": 0},
    },
}


def node_stats(scenario):
    heap_max = scenario["heap_gib"] * GIB
    nodes = {}
    for index, (heap_pct, old_pct, tripped) in enumerate(scenario["nodes"]):
        nodes[f"node-{index}"] = {
            "name": f"opensearch-{index}",
            "jvm": {"mem": {
                "heap_used_percent": heap_pct,
                "heap_max_in_bytes": heap_max,
                "pools": {"old": {"used_in_bytes": heap_max * old_pct // 100}},
            }},
            "breakers": {"parent": {
                "limit_size_in_bytes": int(heap_max * 0.95),
                "tripped": tripped,
            }},
        }
    return {"cluster_name": "mock", "nodes": nodes}


class Handler(BaseHTTPRequestHandler):
    scenario = None
    expected_auth = None

    def do_GET(self):
        if self.headers.get("Authorization") != self.expected_auth:
            return self.reply(401, {"error": "unauthorized"})
        path = self.path.split("?")[0]
        if path == "/_nodes/stats/jvm,breaker":
            return self.reply(200, node_stats(self.scenario))
        if path == "/_cluster/health":
            return self.reply(200, {"cluster_name": "mock",
                                    "number_of_nodes": len(self.scenario["nodes"]),
                                    **self.scenario["health"]})
        self.reply(404, {"error": f"no mock for {path}"})

    def reply(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), required=True)
    parser.add_argument("--port", type=int, default=9200)
    args = parser.parse_args()
    password = os.environ.get("MOCK_OPENSEARCH_PASSWORD", "changeme")
    Handler.scenario = SCENARIOS[args.scenario]
    Handler.expected_auth = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
    print(f"mock OpenSearch '{args.scenario}' on http://127.0.0.1:{args.port}")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
