# ssh-command-adapter

Use a local interactive command as an SSH terminal session, without modifying
your SSH client. Designed for terminal clients such as `tssh` and OpenSSH that
support `ProxyCommand`.

[中文说明](README.zh-CN.md)

```text
tssh / OpenSSH
  └─ ProxyCommand: ssh-command-adapter --stdio
       └─ SSH server over private stdin/stdout pipes
            └─ raw PTY: configured local command
                 └─ destination session
```

The adapter translates SSH `pty-req` and `window-change` requests into PTY
dimensions, relays terminal bytes in both directions, and returns the local
command's exit status. It does not open a listening port or require a daemon.
Each connection starts its own adapter and child command. A target can be any
trusted local terminal client; no particular vendor or gateway is required.

## Install

Requires Go 1.26 or newer. Supported adapter platforms: macOS and Linux.

```sh
git clone https://github.com/xiecheesejohn/ssh-command-adapter.git
cd ssh-command-adapter
sh scripts/install.sh
```

The script builds from this checkout and installs to `~/.local/bin`. It does not
modify your shell startup files, SSH config, or private keys. If that directory
is missing from PATH, add this to your shell startup file and open a new terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Use `INSTALL_DIR=/another/bin sh scripts/install.sh` to choose a different
directory. Re-run the script to update the binary without changing private
configuration. `make install` runs the installer; `make build` builds into the
checkout's `bin` directory for development.

## Quick start

```sh
ssh-command-adapter init --no-client-auth
```

Initialization creates a **new private directory outside the repository**:

- macOS: `~/Library/Application Support/ssh-command-adapter`
- Linux: `$XDG_CONFIG_HOME/ssh-command-adapter`, usually `~/.config/ssh-command-adapter`

The directory contains an Ed25519 SSH host key, pinned `known_hosts`,
`config.json`, and an `ssh_config` snippet. Client keys are unnecessary for this
private stdio connection. Omit `--no-client-auth` to generate client keys instead.
The directory has mode `0700`, files have mode `0600`. Existing state is never
overwritten. Initialize only once; upgrades keep using your existing state.
Use `init --dir /absolute/private/path` for another location; its parent must exist.

When PATH resolves to the installed binary, the generated entry uses its short
name and a fixed local profile. At the default configuration location it
also omits the unnecessary `--config` argument:

```sshconfig
    ProxyCommand ssh-command-adapter --stdio --no-client-auth --target shell
```

If PATH does not resolve to the binary being initialized, the generator retains
its absolute path. GUI clients must inherit an appropriate PATH too.

Simple examples: [command configuration](examples/config.json),
[macOS SSH entry](examples/ssh_config.macos), and
[Linux SSH entry](examples/ssh_config.linux). Set your actual command in the
private JSON file, then paste the matching SSH entry before wildcard blocks.
For custom configuration directories, use the generated paths instead.

The printed command opens a local Bash session for an initial smoke test. Then
edit the private `config.json` to define your actual local terminal command:

```json
{
  "host_key": "host_key",
  "targets": {
    "remote": {
      "command": ["/usr/bin/ssh", "-tt", "user@server.example.com"]
    }
  }
}
```

Command arguments are an array, passed directly to the executable. There is no
implicit shell, string interpolation, or automatic expansion of `~` in command
arguments. Use absolute paths when possible. Key paths are resolved relative to
the configuration file. To validate without connecting:

```sh
ssh-command-adapter --stdio --no-client-auth --target remote --check
```

In the generated `ssh_config`, rename `Host command-shell` to your desired alias,
change `--target shell` to `--target remote`. With `--no-client-auth`, the local
command profile and the SSH username are independent: the profile selects the
trusted command, while the username can carry the destination login user. For a
fixed command, put the destination's actual username in its argument array.
Client-key mode additionally requires `User` to match the profile. Keep the generated
host-verification settings (and client identity settings, if enabled). Then:

```sh
tssh -F /absolute/private/path/ssh_config your-alias
# or
ssh -F /absolute/private/path/ssh_config your-alias
```

To include the alias in your normal `tssh` selector, add this **before broad
`Host *` blocks** in your normal SSH config:

```sshconfig
Include "/absolute/private/path/ssh_config"
```

Remove or rename an older alias with the same name. OpenSSH and tssh generally
take the first value encountered for an option; a prior wildcard or duplicate
entry can override the generated transport, transfer, or expect settings.
The generated entry disables connection multiplexing to isolate each child
process. The original remote `ProxyCommand` and login-time `stty` workaround
are not used for this alias.

### Gateways that require a second login command

If a gateway CLI opens its own shell but does not reliably enter the destination,
configure the target command to open only the gateway. Let tssh send the second
login command after the gateway prompt appears. Override `ExpectCount 0` in the
private generated SSH entry, for example:

```sshconfig
    #!! ExpectCount 1
    #!! ExpectTimeout 300
    #!! ExpectPattern1 *gateway$*
    #!! ExpectSendText1 ssh user@server.example.com\r
```

Use the gateway's actual, distinctive ready prompt. This is a one-time login
interaction, not a resize workaround: subsequent resizes continue through the
adapter's `window-change` handling. File transfer remains owned by the gateway
CLI. Do not combine this with the CLI's own automatic second login or it may
send the command twice. This automation is a tssh feature; ordinary OpenSSH
ignores the `#!!` directives and requires manual second login or a local wrapper.

The same gateway can serve a wildcard entry such as `Host *.example.com`: omit
`HostName localhost` so `%h` remains the destination hostname, and use
`ExpectSendText1 ssh %r@%h\r`. Set `User` to the intended destination username
and use a fixed local target that opens the gateway, e.g. `--target gateway`.
With `--no-client-auth`, all matching hosts and destination usernames reuse that
one command; `tssh root@server.example.com` needs no extra `root` profile.
Do not use `--target %r` for this mode: `%r` is the destination user, not the
local profile. Place this entry before `Host *`.
Alias names are matched before `HostName` expansion; a short alias needs its
own matching entry.

Some tssh versions verify `HostName` even with `HostKeyAlias`. In the adapter's
dedicated `known_hosts` file, add the wildcard to the name field of the existing
key, e.g. `ssh-command-adapter,localhost,*.example.com ssh-ed25519 ...`. Do not
change the key or disable strict checking. This key identifies the local
adapter; the gateway CLI handles destination identity. See the
[wildcard example](examples/ssh_config.wildcard.macos). Ordinary OpenSSH ignores
tssh's automatic second-login directives; this remains an interactive adapter,
not a general-purpose replacement for SSH exec or forwarding.

### Run one command through a gateway

The optional [client helper](scripts/tssh_exec.py) opens a gateway PTY and
submits a second-hop `ssh -T` command. The Go adapter continues to reject SSH
`exec` requests. Its installation and interactive behavior stay unchanged.

1. Configure a gateway-only SSH alias as above. Confirm the gateway supports
   a shell-quoted `ssh -T user@host command` and that destination login works
   without typing into the session. Use a trusted gateway with host verification.
2. Copy [the example profile](examples/exec.example.json) outside the checkout
   to `~/.config/ssh-command-adapter/exec.json` (or under `$XDG_CONFIG_HOME`).
   Use the exact gateway alias as the key. Set `prompt` to a distinctive,
   literal gateway prompt on its own line. Set `host` and `user` to the
   destination's actual hostname and login name. A mismatch stops execution.
3. From the checkout, use the helper directly or opt into the shell alias.

```sh
scripts/tssh-with-exec --exec command-shell 'hostname && id -un'
scripts/tssh-with-exec --exec --timeout 30 command-shell 'df -h | head'
scripts/tssh-with-exec --exec --client ssh command-shell printf '%s\n' 'a b'

# Optional in an interactive Bash or Zsh session
adapter_runner="$PWD/scripts/tssh-with-exec"
alias tssh='"$adapter_runner"'
tssh --exec command-shell 'pwd'
```

Keep the wrapper's filename and leave the original `tssh` on PATH. The
wrapper forwards other arguments unchanged. In scripts, call the wrapper
by path or run `python3 scripts/tssh_exec.py command-shell 'pwd'`.
Use `--config FILE` for a different private profile and `-F FILE` for
the outer SSH config. Put options before the alias.

The helper requires Python 3.8+ locally and Python 3.8+ and Bash on the
destination. It disables tssh's automatic login sequence for this call only.
The destination checks its hostname and effective user before launching Bash.
This check catches routing mistakes. The gateway still handles authentication
and SSH host trust. Command text is visible to the gateway and may appear in
history, audit logs and process arguments. Keep secrets out of it.

One argument is a Bash command. Multiple arguments are quoted individually.
Input is closed. The encoded request must fit on one line of at most 16,000
bytes, including the helper. The gateway may impose a smaller limit.
Output streams and the remote exit code are returned separately. Login has a
60-second deadline. Commands default to 180 seconds. A timeout returns 124,
and a missing or invalid result returns 255. These codes can also come from
the command. If a connection drops, check whether the command took effect
before retrying a write.

### Optional: omit local client key authentication

Since `--stdio` uses private pipes between the SSH client and its own adapter
child, client key authentication is optional. Add `--no-client-auth` to this
entry's `ProxyCommand` and remove `IdentityFile`, `IdentitiesOnly`,
`IdentityAgent`, and `PreferredAuthentications`. The flag requires `--stdio`;
there is no unauthenticated network listener. The SSH username is independent
of the locally selected `--target`; it does not grant local OS privileges.
Only a configured local command can run. `authorized_keys` may be omitted from the
JSON configuration in this mode. Key authentication remains the default when
the flag is absent. `init --no-client-auth` generates this simplified setup directly.

Keep `HostKeyAlias`, `UserKnownHostsFile`, and `StrictHostKeyChecking yes` to
verify the adapter's stable host identity. The SSH protocol still needs a host
key; skipping client key authentication does not remove host verification or
the gateway/destination's own authentication.

The `Host` entry may be pasted directly into `~/.ssh/config` instead of using
an `Include`. Put it before broad wildcard blocks and remove the redundant
include or duplicate alias. The JSON command configuration stays in its private
directory.

## File transfers

The adapter provides binary-safe terminal transport, **not a file-transfer
implementation**. If the configured local command already handles ZMODEM or
trzsz on this computer, let that command own transfer detection. The generated
configuration disables tssh's second transfer interceptor:

```sshconfig
    #!! EnableTrzsz no
    #!! EnableZmodem no
    #!! EnableDragFile no
    #!! EnableOSC52 no
    #!! ExpectCount 0
```

For example, a gateway CLI with its own ZMODEM handler can continue to process
remote `rz` / `sz` requests and local file-selection dialogs. Follow that CLI's
requirements for local and destination `lrzsz` installations.

If the command is a plain SSH client **without its own file-transfer handler**,
you may instead enable tssh's transfer features in this entry. Exactly one
layer should handle the transfer protocol. Actual end-to-end transfers depend
on the selected command and gateway; automated tests verify byte transparency,
not every third-party file-transfer implementation.

## Scope and security

- Interactive PTY sessions only. Remote `exec`, SFTP/SCP subsystems, TCP
  forwarding, agent forwarding, and X11 are not implemented. Tools such as VS
  Code Remote SSH cannot use this adapter as a general SSH server.
- It is an SSH endpoint, not a TCP tunnel to the destination's SSH daemon.
  Authentication to the destination remains the configured command's job.
- Only a configured command can run; remote command strings are rejected.
  Client-key mode requires the authenticated username to match `--target`.
  In private no-client-auth mode, the local ProxyCommand selects the profile
  independently of the destination username.
- Uses a dedicated client key and a pinned host key even though transport is
  over local pipes. It never listens on a network interface.
- Configuration and command executables are trusted local code, running as the
  current OS user. Protect them like your SSH configuration. Do not add secrets
  to command arguments or publish private runtime state.
- Input/output, command arguments, environment, and destination credentials are
  not logged. Only `LANG`, `LC_ALL`, and `LC_CTYPE` SSH environment requests are
  accepted; the child inherits the local environment, except stale SSH/tmux
  session identifiers and `TERM` (set from the PTY request). The local
  `SSH_AUTH_SOCK` is retained so a configured SSH command can use the user's
  existing local agent; incoming SSH agent forwarding remains unsupported.
- Unspecified zero PTY dimensions are ignored, following
  [RFC 4254 section 6.2](https://www.rfc-editor.org/rfc/rfc4254#section-6.2).
  Initial unknown character dimensions default to 80 columns and 24 rows;
  partial resize requests retain the other existing dimensions.
- The child gets a fresh controlling PTY. Terminal modes requested by the SSH
  client are intentionally replaced with raw mode to avoid double echo, CRLF
  conversion, and binary corruption. This is primarily for terminal clients.
- Disconnect or adapter termination sends SIGTERM to the child process group,
  then SIGKILL after two seconds if needed. This cleans up the local client; it
  does not promise to terminate a persistent session on a destination server.

## Vim and terminal-type compatibility

The adapter forwards the SSH client's requested terminal type. Inside tmux this
is commonly `tmux-256color`. Vim error `E437: terminal capability "cm" required`
means Vim could not obtain the required cursor-positioning capability. A successful
`tput colors` result alone does not establish that Vim's terminal description is
complete. Try `TERM=xterm-256color vim file.txt` in the destination session.

To use a compatible terminal type for one profile, prefix its configured command
with `env`, preserving the existing executable and arguments:

```json
{
  "command": ["/usr/bin/env", "TERM=xterm-256color", "/usr/bin/ssh", "-tt", "user@server.example.com"]
}
```

This changes only that child process's environment. For automated second-hop
login, use `ExpectSendText1 TERM=xterm-256color ssh user@server.example.com\r`.
Reconnect after changing the profile. If Vim still reports the error, inspect its
remote configuration and the termcap/terminfo database it uses.

Shell startup files can also use `TERM` to decide whether to enable `dircolors`
and `ls --color=auto`. Changing `TERM` for one Vim invocation does not rerun shell
startup or create an `ls` alias in the existing session. Compare `type ls` after
reconnecting; do not infer shell initialization behavior from ANSI colors alone.

## Keepalives and disconnect diagnostics

Generated configurations set `ServerAliveInterval 0` for the local stdio
connection. Keep this before broader `Host *` defaults. In tssh 0.1.26, the
`ProxyCommand` transport does not refresh the keepalive receive timestamp, so it
can report a keepalive timeout even while the adapter is replying and forwarding
terminal output. This setting disables that local timer; process or pipe closure
still ends the connection. It does not disable keepalives inside the configured
command or a second-hop SSH client.

The adapter answers `keepalive@openssh.com` requests from the outer SSH client.
These keepalives cover only the client-to-local-adapter connection; they do not
reach the configured command's network connection or a second-hop SSH session.
The adapter has no idle-disconnect timer. Configure keepalives separately on
each network SSH client, for example:

```sh
ssh -o ServerAliveInterval=20 -o ServerAliveCountMax=5 user@server.example.com
```

For a command wrapping SSH,
use its documented option forwarding. Keepalives do not prevent server-enforced
session expiry. Do not inject terminal keystrokes as a substitute for keepalives.

Add `--debug-log '/absolute/path/diagnostics.log'` to the adapter's ProxyCommand
arguments for lifecycle diagnostics. The parent directory must exist. New log
files are created with mode 0600 and appended to; process IDs distinguish
connections. Check permissions before reusing an existing file. Logs include
exit codes, signals, byte counts, local keepalive replies and error categories.
The adapter omits error text supplied by peers, terminal contents, command
arguments, environment variables and credentials. Remove the option after
investigation to disable logging. `--debug` instead writes diagnostics to stderr;
prefer a file while using interactive applications to avoid disrupting their UI.

## Tests

```sh
go test -race -timeout 90s ./...
go vet ./...
go build -trimpath -o bin/ssh-command-adapter .
python3 scripts/smoke_clients.py --diagnostics
```

Integration tests use local Unix socket pairs and synthetic terminal processes.
They cover initial/unspecified dimensions, partial and repeated resize
notifications, all 256 byte values, multi-megabyte paste integrity, local-agent
environment preservation, exit/output draining, disconnect cleanup, key/target authentication,
unsupported request rejection, and non-destructive initialization. No real
hosts, credentials, vendor binaries, or destination accounts are needed.
The optional Python smoke test checks installed OpenSSH/tssh clients against a
synthetic local terminal, including configuration paths with spaces. Some tssh
versions return process status zero even when the adapter sends a nonzero SSH
exit status; OpenSSH preserves it. The adapter's exit-status forwarding is
independently asserted by the Go integration tests.
