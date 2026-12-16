# ssh-command-adapter

把本地交互命令变成 SSH 终端会话，让 tssh / OpenSSH 通过 `ProxyCommand`
调用它。无需修改或 fork tssh，主机仍显示在原有选择列表里。

```text
tssh → ProxyCommand → 本地 SSH 适配器 → PTY → 本地登录命令 → 目标机器
```

适配器不监听端口，也不需要后台服务。每次连接按需启动，通过标准输入输出
提供 SSH 协议，处理初始终端大小、后续窗口缩放、终端数据和退出状态。
它不依赖特定厂商或跳板机。

## 使用

需要 Go 1.26+，支持 macOS 和 Linux：

```sh
git clone https://github.com/xiecheesejohn/ssh-command-adapter.git
cd ssh-command-adapter
sh scripts/install.sh
ssh-command-adapter init --no-client-auth
```

安装脚本默认把程序放到 `~/.local/bin`，不修改 shell 或 SSH 配置。
如果该目录不在 PATH 中，在 shell 启动文件里加上这一行，再打开新终端：

```sh
export PATH="$HOME/.local/bin:$PATH"
```

`INSTALL_DIR=/其他目录 sh scripts/install.sh` 可自定义安装位置。
重复运行安装脚本即可更新程序，不覆盖私有配置。已有配置不必再次执行 init。
也可以用 `make install` 安装；`make build` 仅用于在项目 bin 目录内构建。

初始化在仓库外创建私有配置目录：macOS 为
`~/Library/Application Support/ssh-command-adapter`，Linux 通常为
`~/.config/ssh-command-adapter`。目录包含主机密钥、固定主机公钥、
`config.json` 和 `ssh_config`。私有管道连接无需客户端密钥；若需要客户端密钥认证，
初始化时省略 `--no-client-auth`。不会覆盖已有目录。
也可以用 `init --dir /绝对路径` 指定新目录，父目录必须存在。

编辑私有的 `config.json`，把目标定义为一个命令参数数组，例如：

```json
{
  "host_key": "host_key",
  "targets": {
    "work": {
      "command": ["/usr/bin/ssh", "-tt", "user@server.example.com"]
    }
  }
}
```

也可以把 `command` 换成你已验证正常的本地跳板机登录命令。
参数直接传给程序，不经过 shell，不自动展开 `~`，不要将密码写进参数。
密钥路径相对于该配置文件。

在生成的 `ssh_config` 中，把 `Host command-shell` 改为 `Host work`，
把 `--target shell` 改为 `--target work`。免客户端认证时，`--target` 是固定的
本地命令配置名，独立于 SSH 的 `User`；`User` 可以表示远端登录账号。
固定目标的真实用户名写在命令数组里；客户端密钥模式另要求 User 与目标名称一致。
保留生成的主机校验和其他设置。程序在 PATH 中时，默认位置的配置会生成短命令：

```sshconfig
    ProxyCommand ssh-command-adapter --stdio --no-client-auth --target work
```

无需填写项目的长路径，也无需指定默认的 config.json 路径。若初始化时 PATH
指向其他同名程序，生成器会使用当前程序的绝对路径。图形客户端也需继承正确的 PATH。

可直接参考：[精简命令配置](examples/config.json)、
[macOS SSH 配置](examples/ssh_config.macos)、[Linux SSH 配置](examples/ssh_config.linux)。
把真实命令写进私有 JSON，再把对应平台的 Host 条目放进 `~/.ssh/config` 的通配条目之前。
自定义配置目录时，使用 init 生成的路径。

先独立验证：

```sh
tssh -F /私有目录/ssh_config work
```

验证后在 `~/.ssh/config` 的通配 `Host *` **之前**加入：

```sshconfig
Include "/私有目录/ssh_config"
```

移除或重命名原来的同名条目，避免“先出现的配置值优先”造成旧的代理、
Expect 或文件传输配置继续生效。现在执行 `tssh` 即可在原有列表里选择这个主机。

如果跳板机 CLI 只进入跳板机 shell，没有可靠地自动进入最终机器，可以让本地
命令只负责登录跳板机，再由 tssh 等到明确的提示符后发送第二跳命令。
在私有 SSH 条目中把 `ExpectCount 0` 替换为：

```sshconfig
    #!! ExpectCount 1
    #!! ExpectTimeout 300
    #!! ExpectPattern1 *gateway$*
    #!! ExpectSendText1 ssh user@server.example.com\r
```

把提示符换成跳板机实际的就绪提示符，账号和地址只写在私有配置里。
不要同时启用 CLI 自己的自动二跳，否则可能重复执行。这是登录时的一次交互，
后续缩放仍由适配器处理，文件传输仍交给跳板机 CLI。该自动交互仅适用于 tssh；
普通 OpenSSH 会忽略 `#!!` 配置，需手动执行第二跳或使用本地包装命令。

同一个跳板机也可供 `Host *.example.com` 通配条目使用：不要设置
`HostName localhost`，让 `%h` 保留实际目标域名；自动二跳命令写成
`ExpectSendText1 ssh %r@%h\r`。把 `User` 设成默认远端用户名，本地命令配置
固定为 `--target gateway`，该配置只负责打开跳板机。免客户端认证时，所有域名和
远端账号都复用它；`tssh root@server.example.com` 不需要再创建 root 配置。
不要将目标写成 `--target %r`，因为 `%r` 是远端账号，不是本地配置名。
通配条目放在 `Host *` 前面；短别名需单独匹配，不能依赖其 HostName
再次命中通配规则。

部分 tssh 版本不使用 HostKeyAlias 校验，因此需在适配器专用 known_hosts
现有公钥的名称字段加入通配域名，例如 `ssh-command-adapter,localhost,*.example.com`。
不修改公钥，不关闭严格校验。这里校验的是本机适配器，远端身份仍由跳板机 CLI
处理。见[通配示例](examples/ssh_config.wildcard.macos)。普通 OpenSSH 不执行 tssh
的自动二跳指令，该配置也不适用于 SSH exec、端口转发等非交互用途。

## 通过跳板机执行单条命令

可选的[客户端脚本](scripts/tssh_exec.py)打开跳板机终端，在第二跳使用
`ssh -T` 执行命令。Go 适配器仍拒绝 SSH 协议的 `exec` 请求，安装和交互登录方式保持不变。

1. 按上文配置一个只登录跳板机的 SSH 别名。跳板机需要支持带 shell 引号的
   `ssh -T user@host command`，并且第二跳能在无需终端输入的情况下完成认证。
   请使用可信的跳板机并保留 SSH 主机校验。
2. 将[示例配置](examples/exec.example.json)复制到仓库外的
   `~/.config/ssh-command-adapter/exec.json`。如设置了 `XDG_CONFIG_HOME`，
   则使用该目录下的 `ssh-command-adapter/exec.json`。键名必须与 SSH 别名一致。
   `prompt` 填写独占一行的跳板机提示符原文，`host`、`user` 填写目标机真实主机名和登录用户。
3. 在项目目录执行以下命令。需要 `tssh --exec` 写法时，可以在当前 Bash 或 Zsh 中设置别名。

```sh
scripts/tssh-with-exec --exec command-shell 'hostname && id -un'
scripts/tssh-with-exec --exec --timeout 30 command-shell 'df -h | head'
scripts/tssh-with-exec --exec --client ssh command-shell printf '%s\n' 'a b'

adapter_runner="$PWD/scripts/tssh-with-exec"
alias tssh='"$adapter_runner"'
tssh --exec command-shell 'pwd'
```

请保留包装脚本原名，确保 PATH 能找到原版 tssh。其他参数原样转交给 tssh。
自动化任务可用脚本绝对路径，或执行 `python3 scripts/tssh_exec.py command-shell 'pwd'`。
在别名前加 `--config 文件` 指定私有配置，或加 `-F 文件` 指定外层 SSH 配置。

本机和目标机都需要 Python 3.8 以上版本，目标机还需要 Bash。脚本仅对本次连接关闭
tssh 自动二跳，在目标机校验主机名与当前用户后才执行命令。校验可以发现误连，认证及
主机信任仍由跳板机和 SSH 负责。跳板机可以看到命令，历史记录、审计日志和进程参数中也可能出现命令内容，请勿传入密钥或密码。

单个字符串按 Bash 命令执行，多个参数各自保留字面值。标准输入关闭。
编码后的整行请求连同辅助代码最多 16000 字节，跳板机可能有更低限制。
脚本分别返回标准输出、错误输出和远端退出码。登录最多等待 60 秒，命令默认限时
180 秒。超时返回 124，结果缺失或无效返回 255，命令本身也可能返回这两个值。
连接中断时，重试写操作前请先核实执行结果。

## 可选：省略本机客户端密钥认证

`--stdio` 通过客户端与它启动的适配器之间的私有管道通信，没有监听网络端口。
因此可在 `ProxyCommand` 中加入 `--no-client-auth`，并删除 `IdentityFile`、
`IdentitiesOnly`、`IdentityAgent`、`PreferredAuthentications` 四项。
该参数必须与 `--stdio` 一起使用，本地 --target 与远端 SSH 用户名独立，也不改变
本机进程的系统用户权限；只会执行本地指定的固定命令。此时 JSON 中的
`authorized_keys` 可以省略。默认模式仍使用客户端密钥认证。

保留 `HostKeyAlias`、`UserKnownHostsFile` 和 `StrictHostKeyChecking yes`，
用于校验适配器的主机身份。SSH 协议仍需要服务端主机密钥；省略本机客户端认证
不会取消堡垒机或开发机自己的认证。

整个 `Host` 条目也可以直接写进 `~/.ssh/config`，不必使用额外的 Include 文件。
放在通配 Host 条目之前，并移除重复 Include 或同名条目。命令的 JSON 配置
仍放在原私有目录中。

## rz / sz

适配器透明传输终端字节，本身不实现文件传输。
如果本地登录命令已经内置 ZMODEM / trzsz，继续由它处理文件选择和传输。
生成的配置会关闭 tssh 的另一层传输检测：

```sshconfig
    #!! EnableTrzsz no
    #!! EnableZmodem no
    #!! EnableDragFile no
    #!! EnableOSC52 no
    #!! ExpectCount 0
```

不要再套一层 `trzsz -z`。本地和目标机是否需要安装 `lrzsz`，依照所用命令的要求。
若使用不带文件传输处理的普通 SSH 命令，则可改为由 tssh 启用文件传输；
确保只有一层处理协议即可。

## Vim 与终端类型兼容

适配器默认把客户端 PTY 请求的终端类型传给本地命令。在 tmux 内通常是
`tmux-256color`。如果目标机器上的 Vim 报 `E437: terminal capability "cm" required`，
表示 Vim 没能取得必需的光标定位能力；`tput colors` 返回 256 不能单独证明
Vim 使用的终端能力描述完整。可先在目标会话验证：

```sh
TERM=xterm-256color vim file.txt
```

若需要为特定登录配置使用兼容终端类型，可在私有配置的命令前增加 `env`：

```json
{
  "command": ["/usr/bin/env", "TERM=xterm-256color", "/usr/bin/ssh", "-tt", "user@server.example.com"]
}
```

同样可包装原有跳板机登录命令，保留它的其他参数。这只影响该子进程，
无需修改本机 tmux 的终端类型。若使用自动二跳，还可把登录指令写成
`ExpectSendText1 TERM=xterm-256color ssh user@server.example.com\r`。
配置更新后重连；已有会话使用上面的单次 Vim 命令。若仍报错，继续检查远端
Vim 自身的配置及它使用的 termcap/terminfo 数据库。

远端 shell 的启动脚本也可能根据 `TERM` 决定是否启用 `dircolors` 和
`ls --color=auto`。只为一次 Vim 调用修改 `TERM` 不会重新运行 shell 启动脚本，
也不会补上当前会话的 `ls` 别名；请重连后用 `type ls` 比较。ANSI 颜色能够显示，
不等于 shell 已启用默认颜色。

## 保活与断线排查

生成的配置对本机 stdio 连接设置 `ServerAliveInterval 0`，请放在宽泛的
`Host *` 默认配置之前。tssh 0.1.26 的 `ProxyCommand` 路径没有刷新保活接收
时间，因此即使适配器正常回复、终端持续输出，也可能误报保活超时。
该设置只关闭本机这一段的计时器，进程退出或管道关闭仍会结束连接；
本地命令及第二跳 SSH 的网络保活不受影响。

适配器会回复客户端的 `keepalive@openssh.com` 请求，但这个保活只覆盖
`tssh → 本机适配器`。适配器没有空闲断线计时器。本地命令连接跳板机、
以及跳板机上启动的第二跳 SSH，分别需要配置自己的保活。例如对普通 SSH 使用：

```sh
ssh -o ServerAliveInterval=20 -o ServerAliveCountMax=5 user@server.example.com
```

对于包装 SSH 的本地命令，按其文档设置透传选项。不要向终端定时发送空格或回车
模拟保活，这会干扰 Vim、粘贴和文件传输。SSH 保活不能阻止服务器主动执行的
会话到期或登出策略。

在适配器的 `ProxyCommand` 参数中加入 `--debug-log '/绝对路径/diagnostics.log'`
可记录连接生命周期、子进程退出、双向转发结束的原因及字节计数。
新日志文件的权限为 0600，父目录需已存在。复用已有文件前请检查文件权限。
日志只记录错误类别，省略对端提供的错误原文、终端正文、命令参数、环境变量和凭据。多个连接的日志按适配器进程编号区分，文件以追加模式写入。
排查完后移除该参数即可关闭日志。`--debug` 改为输出到标准错误，调试交互式
应用时优先使用日志文件，避免诊断消息干扰画面。

## 支持范围

- 支持交互式 PTY、窗口缩放、输入输出、退出状态和断线后本地进程清理。
- 客户端暂未取得窗口尺寸时使用 80×24；后续尺寸请求中的 0 表示未指定，
  保留对应已有尺寸，支持只更新宽度或高度。
- 保留本机 `SSH_AUTH_SOCK`，供本地登录命令使用已有 ssh-agent；
  仍不支持 SSH 客户端请求的 agent 转发。
- 不支持远程 exec、SFTP/SCP、端口转发、agent 转发或 X11，不能代替完整 SSH
  服务供 VS Code Remote SSH 等使用。
- 每个目标只执行私有配置中固定的命令，拒绝远端传来的任意命令。
- 通过独立密钥认证和固定主机公钥校验，不开放网络端口。
- PTY 使用 raw 模式，避免重复回显、换行转换和二进制损坏，主要用于包装终端客户端。
- 断线后先向本地命令的进程组发送 SIGTERM，最多两秒后发送 SIGKILL；
  这不保证结束远端持久化会话。
- 本地配置、密钥、真实主机和账号必须留在仓库外。程序不记录终端内容或命令参数。

完整说明和测试范围见 [README](README.md)。
