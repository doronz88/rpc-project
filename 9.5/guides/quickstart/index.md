# Quick start

## Run the server

```
Usage: ./rpcserver [-p port] [-o (stdout|syslog|file:filename)]
-h  show this help message
-o  output. can be all of: stdout, syslog and file:filename. can be passed multiple times

Example:
./rpcserver -p 5910 -o syslog -o stdout -o file:/tmp/log.txt
```

## Connect the client

Connect to a running server (`HOSTNAME` is optional — omit it to start without a connection and connect later from the console):

```
rpcclient [HOSTNAME]
# or: python3 -m rpcclient [HOSTNAME]
```

To control the **local** machine (no remote server needed), use:

```
rpclocal
```

Full usage:

```
 Usage: rpcclient [OPTIONS] [HOSTNAME] COMMAND [ARGS]...

 Start the console. If HOSTNAME is provided, connect immediately. Otherwise, start without a
 connection. You can connect later from the console. Provide a subcommand (e.g. `webdav`) to run it
 against HOSTNAME instead of the console.

╭─ Arguments ──────────────────────────────────────────────────────────────────────────────────────╮
│   [HOSTNAME]      <str>                                                                          │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Options ────────────────────────────────────────────────────────────────────────────────────────╮
│ --port                -p      <int>   TCP port to connect to [default: 5910]                     │
│ --rebind-symbols      -r              reload all symbols upon connection                         │
│ --load-all-libraries  -l              load all libraries                                         │
│ --startup-files       -f      <path>  File(s) (python) to run on session start. Multiple files   │
│                                       can be provided.                                           │
│ --help                                Show this message and exit.                                │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────────────────────────╮
│ webdav  Serve a remote PATH (default: /) over WebDAV for local mounting.                         │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
```

Connecting to a jailbroken iOS device

You'll need a TCP tunnel to the device first, e.g. with [pymobiledevice3](https://github.com/doronz88/pymobiledevice3):

```
python3 -m pymobiledevice3 usbmux forward 5910 5910 -vvv
```

## The console: `mgr`, `console`, `p`

You land in an IPython shell with three globals:

- **`mgr`** — client manager: `mgr.create(hostname="127.0.0.1", port=5910)`, `mgr.get(pid)`, `mgr.remove(pid)`, `mgr.clients`, `mgr.clear()`
- **`console`** — context controller: `console.switch(pid)`, or `console.switch()` to pick interactively
- **`p`** — the active client; auto-updated when you switch context (`p.info()`, `p.pid()`, `p.fs.listdir(".")`, `p.spawn([...])`)

`F1` shows help, `F2` shows active contexts, `F3` switches to the previous context, `F4` toggles auto-switch on creation.

The constants and enums the APIs take as arguments are globals too, so the shell needs no import for them: everything in `rpcclient.core.structs.consts` (`O_RDONLY`, `SIGKILL`, `AF_INET6`, `LOCK_EX`, ...) and `rpcclient.clients.darwin.consts` (`SANDBOX_FILTER_PATH`, `COPYFILE_CLONE`, `VM_PROT_READ`, `UF_IMMUTABLE`, ...), and the enums of the subsystems (`CTL`, `KERN`, `TouchEventType`, ...):

```
p.processes.get_by_basename("trustd").sandbox_check("file-read-data", SANDBOX_FILTER_PATH, "/etc/passwd")
p.sysctl.get(CTL.KERN, KERN.OSTYPE)
```

A [script](https://doronz88.github.io/rpc-project/latest/guides/scripting/index.md) imports them from those modules.

```
[Rpc-client]: mgr.create(hostname="127.0.0.1")
Auto-switched to new client PID: 79669
[osx| (79669) rpcserver_macosx]: <MacosClient: 79669 | rpcserver_macosx>
```

## Try it

```
[osx| (78479) rpcserver_macosx]: p.spawn(['sleep', '1'])
SpawnResult(error=0, pid=25047, stdout=<_io.TextIOWrapper ...>)

[osx| (78479) rpcserver_macosx]: p.fs.listdir('.')
['common.c', 'Makefile', 'rpcserver.c', ...]

[osx| (78479) rpcserver_macosx]: p.processes.get_self().fds()
[FileFd(fd=0, path='/dev/ttys000'), ...]
```

Explore the rest through `p`. Next: [Calling native functions](https://doronz88.github.io/rpc-project/latest/guides/calling-native-functions/index.md).
