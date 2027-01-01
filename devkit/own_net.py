#!/usr/bin/env python3
"""Runs a command in a network of its own: own_net.py [PORT ...] -- COMMAND

Chrome drops what it is loading whenever this computer's network changes, as it does when any container starts. In here nothing changes,
so no browser test needs a second try. Each PORT of this computer's 127.0.0.1 can be reached from inside, for a site that runs in Docker.
"""
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading


def carry(a: socket.socket, b: socket.socket) -> None:
    try:
        while data := a.recv(65536):
            b.sendall(data)
    except OSError:
        pass
    try:
        b.shutdown(socket.SHUT_WR)  # the other way may still have something to say
    except OSError:
        pass


def join(a: socket.socket, reach) -> None:
    with a:
        try:
            b = reach()
        except OSError:
            return
        with b:
            back = threading.Thread(target=carry, args=(b, a), daemon=True)
            back.start()
            carry(a, b)
            back.join()


def relay(door: socket.socket, reach) -> None:
    """Whatever knocks at `door` is led to what `reach` opens."""
    door.listen(128)

    def serve():
        while True:
            a, _ = door.accept()
            threading.Thread(target=join, args=(a, reach), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()


def unix(path: str) -> socket.socket:
    s = socket.socket(socket.AF_UNIX)
    s.connect(path)
    return s


def wait(command: list[str]) -> int:
    p = subprocess.Popen(command)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda n, _: p.send_signal(n))
    code = p.wait()
    return code if code >= 0 else 128 - code


def main(args: list[str]) -> int:
    inside = args[:1] == ["--inside"]
    folder = args[1] if inside else ""
    args = args[2:] if inside else args
    ports, command = [int(p) for p in args[: args.index("--")]], args[args.index("--") + 1 :]
    if inside:
        for p in ports:
            door = socket.socket()
            door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            door.bind(("127.0.0.1", p))
            relay(door, lambda p=p: unix(f"{folder}/{p}"))
        return wait(command)
    with tempfile.TemporaryDirectory(prefix="own-net-", dir="/tmp") as folder:  # short: a socket's path has a limit
        for p in ports:
            door = socket.socket(socket.AF_UNIX)
            door.bind(f"{folder}/{p}")
            relay(door, lambda p=p: socket.create_connection(("127.0.0.1", p)))
        return wait(["bwrap", "--dev-bind", "/", "/", "--unshare-net", "--die-with-parent", sys.executable, os.path.abspath(__file__), "--inside", folder, *map(str, ports), "--", *command])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
