#!/usr/bin/env python3
"""Run a command through a configured tssh gateway with a second SSH hop."""

import argparse
import contextlib
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import shlex
import signal
import struct
import subprocess
import sys
import termios
import time

LOGIN_TIMEOUT = 60
MAX_LINE = 16000

# The gateway PTY merges stdout and stderr. Tag the two streams before they
# reach it. The remote command travels as a separate argument, never as code
# interpolated into this Python program.
REMOTE = r'''
import json, os, pwd, select, signal, socket, subprocess, sys, time
host, user, nonce, limit, command = sys.argv[1:]

def emit(kind, value):
    print(nonce + json.dumps([kind, value]), flush=True)

print()
if socket.gethostname() != host or pwd.getpwuid(os.geteuid()).pw_name != user:
    emit("mismatch", 255)
    sys.exit(255)

emit("ready", 0)
end = time.monotonic() + int(limit)
p = subprocess.Popen(["/bin/bash", "-c", json.loads(command)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
streams = {p.stdout: 1, p.stderr: 2}
try:
    while streams:
        left = end - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired("command", int(limit))
        for f in select.select(list(streams), [], [], left)[0]:
            block = os.read(f.fileno(), 4096)
            if block:
                emit(streams[f], block.decode("utf-8", "surrogateescape"))
            else:
                del streams[f]
    rc = p.wait(timeout=max(0, end - time.monotonic()))
    emit("status", rc if rc >= 0 else 128 - rc)
except subprocess.TimeoutExpired:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    p.wait()
    emit("timeout", 124)
'''


class Failed(Exception):
    """A connection or protocol error with a message safe to display."""


def profile(path, alias):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", alias):
        raise Failed("Invalid gateway alias")
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))[alias]
        user, host, prompt = (settings[k] for k in ("user", "host", "prompt"))
    except (KeyError, TypeError, ValueError) as exc:
        raise Failed("Missing or invalid gateway profile") from exc
    if not all(isinstance(v, str) for v in (user, host, prompt)):
        raise Failed("Profile values must be strings")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", user):
        raise Failed("Invalid destination username")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise Failed("Invalid destination hostname")
    if not prompt.isprintable() or not 3 <= len(prompt.strip()) <= 256:
        raise Failed("Set a distinctive, printable gateway prompt")
    return user, host, prompt.rstrip().encode()


def make_line(user, host, nonce, timeout, command):
    # Quote separately for the gateway and destination shells. Escape line
    # breaks and control characters before sending anything to the terminal.
    remote = shlex.join(["python3", "-I", "-c", "exec(" + json.dumps(REMOTE) + ")",
                         host, user, nonce, str(timeout), json.dumps(command)])
    wire = shlex.join(["ssh", "-T", user + "@" + host, remote]).encode("ascii")
    if len(wire) > MAX_LINE:
        raise Failed("Encoded command exceeds the single-line limit")
    return wire + b"\r"


@contextlib.contextmanager
def login(client, alias, ssh_config):
    # Replace the normal second-hop automation for this invocation only.
    args = ["tssh", "-o", "ExpectCount=0", "-t"] if client == "tssh" else ["ssh", "-tt"]
    if ssh_config:
        args.extend(["-F", ssh_config])
    master, slave = pty.openpty()
    try:
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 4096, 0, 0))
            proc = subprocess.Popen(args + [alias], stdin=slave, stdout=slave, stderr=slave,
                                    env=dict(os.environ, TERM="xterm-256color"),
                                    start_new_session=True)
        finally:
            os.close(slave)
        try:
            yield master
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    finally:
        os.close(master)


def read_block(fd, deadline):
    left = deadline - time.monotonic()
    if left <= 0 or not select.select([fd], [], [], left)[0]:
        raise TimeoutError
    try:
        data = os.read(fd, 65536)
    except OSError as exc:
        if exc.errno != errno.EIO:
            raise
        data = b""
    if not data:
        raise Failed("Connection closed without a complete result")
    return data


def at_prompt(buf, prompt):
    return buf.rsplit(b"\n", 1)[-1].rsplit(b"\r", 1)[-1].rstrip() == prompt


def wait_for_prompt(fd, deadline, prompt, tail=b""):
    while not at_prompt(tail, prompt):
        tail = (tail + read_block(fd, deadline))[-4096:]


def send_line(fd, line, deadline):
    # A long line can fill both PTY buffers. Drain echo while writing.
    os.set_blocking(fd, False)
    try:
        while line:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            r, w, _ = select.select([fd], [fd], [], left)
            if r and not os.read(fd, 65536):
                raise Failed("Connection closed during submission")
            if w:
                line = line[os.write(fd, line[:1024]):]
    finally:
        os.set_blocking(fd, True)


def collect(fd, nonce, deadline, timeout, prompt):
    prefix = nonce.encode() + b"["
    buf = b""
    ready = False
    while True:
        buf += read_block(fd, deadline)
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            if not raw.startswith(prefix):
                if ready and raw.strip():
                    raise Failed("Unexpected data in command output")
                continue
            try:
                kind, value = json.loads(raw[len(nonce):])
            except (TypeError, ValueError) as exc:
                raise Failed("Malformed result frame") from exc
            if kind == "mismatch":
                raise Failed("Destination hostname or user mismatch. Command refused")
            if not ready and kind == "ready" and value == 0:
                ready = True
                deadline = time.monotonic() + timeout + 5
            elif ready and type(kind) is int and kind in (1, 2) and isinstance(value, str):
                stream = sys.stdout.buffer if kind == 1 else sys.stderr.buffer
                stream.write(value.encode("utf-8", "surrogateescape"))
                stream.flush()
            elif ready and kind in ("status", "timeout") and type(value) is int and 0 <= value <= 255:
                if kind == "timeout":
                    print("Remote command timed out", file=sys.stderr)
                # Logout failure cannot invalidate a complete result.
                with contextlib.suppress(OSError, Failed):
                    wait_for_prompt(fd, time.monotonic() + 1.5, prompt, buf)
                    os.write(fd, b"exit\r")
                return value
            else:
                raise Failed("Unexpected result frame")
        if at_prompt(buf, prompt):
            raise Failed("Gateway returned without a result. Check destination login and Python 3")
        if len(buf) > 131072:
            raise Failed("Oversized result frame")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_dir = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    parser.add_argument("--config", type=Path, default=default_dir / "ssh-command-adapter/exec.json",
                        help="private JSON mapping from tssh aliases to gateway profiles")
    parser.add_argument("--client", choices=("tssh", "ssh"), default="tssh",
                        help="outer SSH client (default: tssh)")
    parser.add_argument("-F", dest="ssh_config", help="SSH configuration for the outer client")
    parser.add_argument("--timeout", type=int, default=180, help="remote command time limit in seconds")
    parser.add_argument("alias", help="exact tssh gateway alias")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 86400:
        parser.error("--timeout must be between 1 and 86400 seconds")
    if not args.command or not args.command[0].strip():
        parser.error("provide a command")
    command = args.command[0] if len(args.command) == 1 else shlex.join(args.command)
    user, host, prompt = profile(args.config, args.alias)
    nonce = secrets.token_hex(16)
    line = make_line(user, host, nonce, args.timeout, command)
    with login(args.client, args.alias, args.ssh_config) as fd:
        deadline = time.monotonic() + LOGIN_TIMEOUT
        wait_for_prompt(fd, deadline, prompt)
        send_line(fd, line, deadline)
        return collect(fd, nonce, deadline, args.timeout, prompt)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except TimeoutError:
        print("Timed out waiting for gateway authentication or command results", file=sys.stderr)
        sys.exit(124)
    except BrokenPipeError:
        sys.exit(141)
    except (Failed, OSError, ValueError) as exc:
        print("tssh-exec:", exc, file=sys.stderr)
        sys.exit(255)
