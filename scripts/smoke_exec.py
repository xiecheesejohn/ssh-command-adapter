#!/usr/bin/env python3
"""Check the command runner with the real adapter and an offline gateway."""

import argparse
import json
import os
from pathlib import Path
import pwd
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile


def gateway(mode):
    # Invoked inside the adapter PTY. Parse both quoting layers without
    # actually running a second ssh client or connecting to a network.
    sys.stdout.write("login banner\r\ngateway$ ")
    sys.stdout.flush()
    line = bytearray()
    while b"\r" not in line:
        block = os.read(0, 1024)
        if not block:
            return 1
        line.extend(block)
    if mode == "disconnect":
        print("private gateway text", flush=True)
        return 0
    request = shlex.split(line.decode("ascii"))
    if len(request) != 4 or request[:2] != ["ssh", "-T"]:
        return 2
    args = shlex.split(request[3])
    if args[:3] != ["python3", "-I", "-c"] or request[2] != args[5] + "@" + args[4]:
        return 3
    os.write(1, line + b"\n")  # terminal echo must not become command output
    result = subprocess.run([sys.executable, *args[1:]])
    sys.stdout.write("gateway$ ")
    sys.stdout.flush()
    os.read(0, 1024)
    return result.returncode


def check(adapter, root, client):
    state = root / "private state"
    subprocess.run([str(adapter), "init", "--no-client-auth", "--dir", str(state)],
                   capture_output=True, check=True)
    settings = state / "config.json"
    config = json.loads(settings.read_text())
    helper = [sys.executable, str(Path(__file__).resolve()), "gateway"]
    config["targets"]["shell"]["command"] = helper + ["normal"]
    settings.write_text(json.dumps(config))
    ssh_config = state / "ssh_config"
    ssh_config.write_text(ssh_config.read_text().replace(
        "#!! ExpectCount 0", "#!! ExpectCount 1\n    #!! ExpectPattern1 *gateway$*\n"
        r"    #!! ExpectSendText1 unexpected\r"))
    path = root / "exec.json"
    host, user = socket.gethostname(), pwd.getpwuid(os.geteuid()).pw_name

    def run(*args, hostname=host, username=user, timeout=8, alias="command-shell"):
        profile = {"prompt": "gateway$", "user": username, "host": hostname}
        path.write_text(json.dumps({"command-shell": profile}))
        return subprocess.run(
            [str(Path(__file__).with_name("tssh-with-exec")), "--exec", "--client", client,
             "--config", str(path), "-F", str(ssh_config), "--timeout", str(timeout), alias, *args],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=15)

    def require(ok, case):
        if not ok:
            raise RuntimeError(f"{client} gateway command test failed ({case})")

    result = run("printf '%s' 'hello 世界' | cat\nprintf 'error' >&2\nexit 37")
    require((result.returncode, result.stdout, result.stderr) ==
            (37, "hello 世界".encode(), b"error"), "multiline shell, streams and status")
    literal = "a 'quoted' string; $(echo literal) $HOME\n"
    result = run("printf", "%s", literal)
    require((result.returncode, result.stdout, result.stderr) == (0, literal.encode(), b""), "argv")
    result = run("python3 -c 'import sys;sys.stdout.buffer.write(bytes(range(256))*50)'")
    require(result.returncode == 0 and result.stdout == bytes(range(256)) * 50, "binary")
    result = run("sleep 10", timeout=1)
    require(result.returncode == 124 and b"timed out" in result.stderr, "deadline")
    for key, value in (("hostname", "different.invalid"), ("username", "different-user")):
        result = run("echo unexpected", **{key: value})
        require(result.returncode == 255 and not result.stdout and b"mismatch" in result.stderr,
                "destination " + key)
    for kw in ({"alias": "unknown"}, {"hostname": "-option"}, {"username": "user; false"}):
        result = run("echo unexpected", **kw)
        require(result.returncode == 255 and not result.stdout, "invalid profile")
    result = run("x" * 16001)
    require(result.returncode == 255 and b"single-line" in result.stderr, "oversized input")
    config["targets"]["shell"]["command"] = helper + ["disconnect"]
    settings.write_text(json.dumps(config))
    result = run("echo unexpected")
    require(result.returncode == 255 and not result.stdout and b"private" not in result.stderr,
            "connection loss")
    print(f"{client}: offline second-hop execution, stream integrity and failure handling PASS")


if __name__ == "__main__":
    if sys.argv[1:2] == ["gateway"]:
        sys.exit(gateway(sys.argv[2]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", default="bin/ssh-command-adapter")
    options = parser.parse_args()
    for name in ("ssh", "tssh"):
        if shutil.which(name):
            with tempfile.TemporaryDirectory(prefix="adapter-exec-") as tmp:
                check(Path(options.adapter).resolve(), Path(tmp), name)
        else:
            print(f"{name}: skipped (not installed)")
