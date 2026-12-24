"""A minimal MCP client for stdio servers: newline-delimited JSON-RPC 2.0."""
import json
import os
import queue
import shutil
import subprocess
import threading
import time

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "mcpcheck", "version": "0.1.0"}


class ServerError(Exception):
    """The server could not be started or stopped answering."""


class StdioClient:
    def __init__(self, command, args=(), env=None, cwd=None):
        self.command = command
        self.args = list(args)
        self.env = env or {}
        self.cwd = cwd
        self.proc = None
        self._q = queue.Queue()
        self._next_id = 0
        self.stdout_noise = []      # non-JSON lines the server wrote to stdout
        self.stderr_tail = []       # last lines of stderr, for error messages
        self.notifications = []
        self.server_requests = []   # methods the server asked *us* to run

    # ---------------------------------------------------------- process
    def start(self):
        exe = shutil.which(self.command) or self.command  # finds npx.cmd etc. on Windows
        env = dict(os.environ)
        env.update({k: str(v) for k, v in self.env.items()})
        try:
            self.proc = subprocess.Popen(
                [exe] + self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env, cwd=self.cwd, bufsize=0)
        except OSError as e:
            raise ServerError(f"could not start `{self.command}`: {e.strerror or e}")
        threading.Thread(target=self._read_stdout, daemon=True).start()
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()

    def _read_stdout(self):
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                if len(self.stdout_noise) < 20:
                    self.stdout_noise.append(line[:200])
                continue
            if isinstance(msg, list):  # JSON-RPC batch
                for m in msg:
                    self._q.put(m)
            else:
                self._q.put(msg)
        self._q.put(None)  # EOF

    def _read_stderr(self):
        for raw in iter(self.proc.stderr.readline, b""):
            self.stderr_tail.append(raw.decode("utf-8", "replace").rstrip())
            del self.stderr_tail[:-30]

    def close(self):
        if not self.proc:
            return
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)

    # ---------------------------------------------------------- messaging
    def _send(self, msg):
        data = (json.dumps(msg) + "\n").encode("utf-8")
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ServerError("the server closed its input" + self._stderr_hint())

    def _exit_message(self):
        # stdout can close a moment before the OS reports the exit code (seen on Windows)
        try:
            code = self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            return "the server closed its output but kept running" + self._stderr_hint()
        self._stderr_thread.join(timeout=1)  # let the stderr reader finish
        return f"the server exited (code {code})" + self._stderr_hint()

    def _stderr_hint(self):
        tail = [l for l in self.stderr_tail if l.strip()][-3:]
        return (": " + " | ".join(tail)[:400]) if tail else ""

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)

    def request(self, method, params=None, timeout=30):
        self._next_id += 1
        rid = self._next_id
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise ServerError(f"no answer to `{method}` within {timeout:g}s" + self._stderr_hint())
            try:
                m = self._q.get(timeout=min(left, 0.5))
            except queue.Empty:
                if self.proc.poll() is not None and self._q.empty():
                    raise ServerError(self._exit_message())
                continue
            if m is None:
                raise ServerError(self._exit_message())
            if not isinstance(m, dict):
                continue
            if "method" in m and "id" in m:          # a request from the server
                self.server_requests.append(m.get("method"))
                if m["method"] == "ping":
                    self._send({"jsonrpc": "2.0", "id": m["id"], "result": {}})
                else:
                    self._send({"jsonrpc": "2.0", "id": m["id"],
                                "error": {"code": -32601, "message": "not supported by mcpcheck"}})
                continue
            if "method" in m:                          # a notification
                self.notifications.append(m.get("method"))
                continue
            if m.get("id") != rid:
                continue
            if "error" in m:
                err = m["error"] or {}
                raise RpcError(method, err.get("code"), err.get("message", ""))
            return m.get("result")

    def list_all(self, method, key, timeout=30, max_pages=50):
        items, cursor = [], None
        for _ in range(max_pages):
            res = self.request(method, {"cursor": cursor} if cursor else {}, timeout) or {}
            items.extend(res.get(key) or [])
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return items


class RpcError(Exception):
    def __init__(self, method, code, message):
        super().__init__(f"`{method}` failed: {message} (code {code})")
        self.code = code


def inspect(command, args=(), env=None, cwd=None, timeout=60):
    """Start a server, list everything it offers, stop it. Returns a dict (raises ServerError)."""
    c = StdioClient(command, args, env, cwd)
    t0 = time.time()
    c.start()
    try:
        init = c.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                        "clientInfo": CLIENT_INFO}, timeout) or {}
        startup = time.time() - t0
        c.notify("notifications/initialized")
        caps = init.get("capabilities") or {}
        out = {"init": init, "startup_seconds": round(startup, 2), "tools": [], "prompts": [], "resources": [],
               "errors": []}
        for cap, method, key in (("tools", "tools/list", "tools"), ("prompts", "prompts/list", "prompts"),
                                 ("resources", "resources/list", "resources")):
            if cap not in caps:
                continue
            try:
                out[key] = c.list_all(method, key, timeout=min(timeout, 30))
            except RpcError as e:
                out["errors"].append(str(e))
        out["stdout_noise"] = list(c.stdout_noise)
        out["server_requests"] = list(c.server_requests)
        return out
    finally:
        c.close()
