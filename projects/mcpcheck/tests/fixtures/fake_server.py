"""A tiny MCP stdio server for tests. Usage: fake_server.py <mode>

good   - well-behaved server with 2 tools, 1 prompt
bad    - prints junk to stdout, broken schemas, duplicate and bad names
crash  - exits before answering
hang   - never answers
paged  - tools/list split over 3 pages, plus a ping request to the client
big    - one tool with a huge description
"""
import json
import sys

mode = sys.argv[1] if len(sys.argv) > 1 else "good"
if mode == "crash":
    sys.stderr.write("Error: missing API_KEY environment variable\n")
    sys.exit(3)

GOOD = [
    {"name": "get_weather", "description": "Get the current weather for a city. Returns temperature and conditions.",
     "inputSchema": {"type": "object", "properties": {"city": {"type": "string", "description": "City name"}},
                     "required": ["city"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "delete_note", "description": "Delete a saved note by its id. This cannot be undone.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string", "description": "Note id"}},
                     "required": ["id"]},
     "annotations": {"destructiveHint": True}},
]
BAD = [
    {"name": "search", "description": "Search",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "str"}}, "required": ["q", "limit"]}},
    {"name": "search", "description": "Search again, a second tool with the same name as the first.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "files.write", "description": "Write a file to disk at the given path, replacing what is there.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}}}},
    {"name": "has space", "description": "A tool whose name has a space in it, which the spec doesn't allow."},
    {"name": "lookup", "description": "Look something up by key in the shared lookup table.",
     "inputSchema": {"type": "array", "items": {"$ref": "#/$defs/missing"}},
     "outputSchema": {"type": "string"}},
]


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


if mode == "bad":
    sys.stdout.write("Starting fake server v1...\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if mode == "hang":
        continue
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        caps = {"tools": {}, "prompts": {}}
        info = {"name": "fake", "version": "1.0"}
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": caps,
                                                      "serverInfo": info}})
    elif method == "tools/list":
        if mode == "paged":
            cursor = (msg.get("params") or {}).get("cursor")
            page = int(cursor) if cursor else 0
            if page == 0:
                send({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
            tool = dict(GOOD[0], name=f"tool_{page}")
            result = {"tools": [tool]}
            if page < 2:
                result["nextCursor"] = str(page + 1)
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        elif mode == "big":
            t = dict(GOOD[0], description="Very detailed instructions. " * 400)
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [t]}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": BAD if mode == "bad" else GOOD}})
    elif method == "prompts/list":
        if mode == "bad":
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "prompts are broken"}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "result": {"prompts": [{"name": "summarize"}]}})
    else:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})
