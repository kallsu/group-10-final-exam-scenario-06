"""Loopback-only, independently switchable TCP proxies for disposable SQL tests.

Run `python tools/s06_fault_proxy.py serve --help` and `control --help`.
This forwards bytes only; it never inspects SQL or modifies database data.
"""
import argparse
import json
import os
from pathlib import Path
import select
import signal
import socket
import socketserver
import sys
import threading


class Gate:
    """Serialize interruption against newly connected clients and drop active pairs."""
    def __init__(self):
        self.lock = threading.Lock()
        self.blocked = False
        self.connections = set()

    def register(self, pair):
        with self.lock:
            if self.blocked:
                return False
            self.connections.add(pair)
            return True

    def remove(self, pair):
        with self.lock:
            self.connections.discard(pair)

    def set_blocked(self, blocked):
        with self.lock:
            self.blocked = blocked
            if blocked:
                for pair in tuple(self.connections):
                    for sock in pair:
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        sock.close()
            return len(self.connections)

    def status(self):
        with self.lock:
            return {"blocked": self.blocked, "active_connections": len(self.connections)}


class TCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, upstream_port, gate):
        self.upstream_port, self.gate = upstream_port, gate
        super().__init__(address, Forwarder)


class Forwarder(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            upstream = socket.create_connection(("127.0.0.1", self.server.upstream_port), timeout=2)
        except OSError:
            return
        upstream.settimeout(None)
        pair = (self.request, upstream)
        if not self.server.gate.register(pair):
            upstream.close()
            return
        try:
            while True:
                readable, _, _ = select.select(pair, [], [], 1)
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is self.request else self.request).sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            self.server.gate.remove(pair)
            upstream.close()


class ControlServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path, gates, ports):
        self.gates, self.ports = gates, ports
        super().__init__(path, ControlHandler)


class ControlHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            request = self.rfile.readline(129)
            if len(request) > 128 or not request.endswith(b"\n"):
                raise ValueError("invalid request")
            parts = request.decode("ascii").strip().split()
            if len(parts) == 1 and parts[0] == "status":
                response = {name: {**gate.status(), "port": self.server.ports[name]}
                            for name, gate in self.server.gates.items()}
            elif len(parts) == 2 and parts[0] in ("interrupt", "restore") and parts[1] in self.server.gates:
                gate = self.server.gates[parts[1]]
                gate.set_blocked(parts[0] == "interrupt")
                response = {parts[1]: gate.status()}
            else:
                raise ValueError("invalid request")
        except (UnicodeError, ValueError, OSError):
            response = {"error": "invalid request"}
        self.wfile.write((json.dumps(response, sort_keys=True) + "\n").encode())


def control(path, command, side=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(path))
        client.sendall((command + (" " + side if side else "") + "\n").encode("ascii"))
        with client.makefile("rb") as stream:
            result = json.loads(stream.readline(1024))
    if "error" in result:
        raise ValueError("invalid control request")
    return result


def check(control_socket):
    """Check SQL connectivity through the configured proxies; never print DSNs."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    status = control(control_socket, "status")
    result = {}
    for side in ("read", "write"):
        try:
            dsn = os.environ[f"S06_FAULT_{side.upper()}_URL"]
            fields = conninfo_to_dict(dsn)
            # The check must not accidentally bypass the controlled path.
            if (fields.get("host") != "127.0.0.1" or
                    fields.get("port") != str(status[side]["port"]) or
                    any(key in fields for key in ("hostaddr", "service"))):
                raise ValueError("check URL must address the corresponding loopback proxy")
            if status[side]["blocked"]:
                result[side] = "interrupted"
                continue
            with psycopg.connect(dsn, connect_timeout=3) as connection:
                row = connection.execute("SELECT 1").fetchone()
                result[side] = "reachable" if row == (1,) else "unavailable"
        except (KeyError, ValueError, psycopg.Error):
            result[side] = "unavailable"
    return result


def port(value):
    value = int(value)
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return value


def serve(args):
    if len({args.read_port, args.write_port, args.upstream_port}) != 3:
        raise ValueError("read, write and upstream ports must be distinct")
    path = Path(args.control_socket)
    if not path.parent.is_dir():
        raise ValueError("control socket parent directory must exist")
    parent = path.parent.stat()
    if parent.st_mode & 0o077 or (hasattr(os, "getuid") and parent.st_uid != os.getuid()):
        raise ValueError("control socket directory must be private and owned by the current user")
    gates = {"read": Gate(), "write": Gate()}
    servers = []
    socket_created = False
    try:
        # Exclusive bind: never unlink an existing socket or overwrite another process.
        old_umask = os.umask(0o177)
        try:
            servers.append(ControlServer(str(path), gates, {"read": args.read_port, "write": args.write_port}))
            socket_created = True
        finally:
            os.umask(old_umask)
        os.chmod(path, 0o600)
        servers.append(TCPServer(("127.0.0.1", args.read_port), args.upstream_port, gates["read"]))
        servers.append(TCPServer(("127.0.0.1", args.write_port), args.upstream_port, gates["write"]))
        stopped = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda _signum, _frame: stopped.set())
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for thread in threads:
            thread.start()
        print(json.dumps({"status": "ready", "read_port": args.read_port,
                          "write_port": args.write_port, "upstream_port": args.upstream_port}), flush=True)
        stopped.wait()
        for gate in gates.values():
            gate.set_blocked(True)
        for server in servers:
            server.shutdown()
        for thread in threads:
            thread.join(timeout=3)
    finally:
        for server in reversed(servers):
            server.server_close()
        if socket_created:
            path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    start = sub.add_parser("serve", help="start two loopback SQL proxies")
    start.add_argument("--upstream-port", type=port, required=True, help="disposable PostgreSQL port on 127.0.0.1")
    start.add_argument("--read-port", type=port, required=True)
    start.add_argument("--write-port", type=port, required=True)
    start.add_argument("--control-socket", required=True, help="new Unix socket path in a private directory")
    cmd = sub.add_parser("control", help="interrupt, restore or inspect a running proxy")
    cmd.add_argument("--control-socket", required=True)
    cmd.add_argument("action", choices=("interrupt", "restore", "status"))
    cmd.add_argument("side", nargs="?", choices=("read", "write"))
    health = sub.add_parser("check", help="check SQL connectivity through both configured proxies")
    health.add_argument("--control-socket", required=True)
    args = parser.parse_args(argv)
    if args.mode == "control" and ((args.action == "status") != (args.side is None)):
        parser.error("status takes no side; interrupt and restore require a side")
    try:
        if args.mode == "serve":
            serve(args)
        elif args.mode == "control":
            print(json.dumps(control(args.control_socket, args.action, args.side), sort_keys=True))
        else:
            result = check(args.control_socket)
            print(json.dumps(result, sort_keys=True))
            return 0 if all(value == "reachable" for value in result.values()) else 1
    except (OSError, ValueError, ImportError) as exc:
        print(f"error: proxy operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
