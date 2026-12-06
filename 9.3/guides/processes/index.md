# Processes

`p.spawn()` runs commands on the remote host. The `processes` subsystem (`p.processes`) lists the running processes and returns `Process` objects that let you inspect another process, read and write its memory, and signal it. The base client only provides `kill()` and `waitpid()`. Everything else on this page needs a Darwin (macOS/iOS) client.

Note

The examples use the interactive console, where calls are awaited automatically. In a script, `await` each call (`proc = await p.processes.get_by_pid(1)`). See [Scripting](https://doronz88.github.io/rpc-project/latest/guides/scripting/index.md).

## Running commands with spawn

`spawn()` runs `argv` with `envp` and forwards the process's stdin and stdout/stderr. By default it runs `/bin/sh` attached to your terminal, so `p.spawn()` gives you an interactive remote shell:

```
p.spawn()                                   # interactive /bin/sh
p.spawn(['/bin/ls', '-la', '/'])            # output goes to sys.stdout
```

It returns a `SpawnResult(error, pid, stdout)`. `stdin` takes a file object or a string to feed to the process, and `stdout` takes any file object that should receive both stdout and stderr:

```
from io import StringIO

out = StringIO()
result = p.spawn(['/bin/echo', 'hello'], stdin='', stdout=out)
result.error                # 0 on success
out.getvalue()              # 'hello\n'
```

Pass `raw_tty=True` to put your local terminal in raw mode for the session, which helps with full-screen programs. With `background=True`, `spawn()` returns as soon as the process starts, and `error` and `stdout` are `None`:

```
result = p.spawn(['/bin/sleep', '60'], stdout=StringIO(), stdin='', background=True)
p.processes.kill(result.pid)
```

## Finding processes

```
p.processes.list()                       # every running process, as Process objects
p.processes.get_self()                   # the rpcserver process itself
p.processes.get_by_pid(1)                # raises ArgumentError if no such pid
p.processes.get_by_basename('launchd')   # exact match on the executable's file name
p.processes.get_by_name('launchd')       # exact match on the kernel's process name (pbi_name)
p.processes.grep('Spring')               # every process whose basename contains the string
```

You can also look processes up by what they have open:

```
p.processes.get_processes_by_listening_port(5910)   # processes with a socket listening on the port
p.processes.fuser('/var/log/system.log')            # processes with the file open
p.processes.lsof()                                  # {pid: [Fd, ...]} for every process you can read
```

## Inspecting a process

Keep the `Process` in a variable. `pid` is a plain property. Everything else is a method, so call it:

```
proc = p.processes.get_by_basename('launchd')
proc.pid                 # 1
proc.path()              # '/sbin/launchd'
proc.basename()          # 'launchd'
proc.name()
proc.bundle_id()         # code-signing identity, e.g. 'com.apple.Preferences'; None if unsigned
proc.ppid(), proc.uid(), proc.gid(), proc.ruid(), proc.rgid()
proc.parent()            # the parent as a Process
proc.children()          # the direct children, as Process objects
proc.cwd()               # current working directory
proc.start_time()        # datetime (arm64 only)
proc.arguments()         # [], the arguments after argv[0]; proc.procargs2().argv holds all of argv
proc.environ()           # {'PATH': '...', ...}
proc.cdhash()            # bytes
proc.entitlements()      # dict of the entitlements the kernel holds for it; {} if it has none
proc.priority()          # nice value; change it with proc.set_priority(10)
```

`task_all_info()`, `task_vm_info()` and `procargs2()` return the raw parsed kernel structures. So do `rusage()` (`rusage_info_v4`: cpu time, `ri_phys_footprint`, disk I/O, wakeups) and `jetsam_info()` (jetsam `priority`, memory `limit` in MB and `state`); `jetsam_info()` needs `rpcserver` to run as root.

### Sandbox

`is_sandbox_enforced()` tells whether the kernel enforces any sandbox profile on the process, a system profile included, so it does not mean the process is containerized. `sandbox_check()` asks whether the sandbox allows an operation, optionally on a path or a Mach service name:

```
proc = p.processes.get_by_basename('trustd')
proc.is_sandbox_enforced()                                                        # True
proc.sandbox_check('file-write-data', SANDBOX_FILTER_PATH, '/etc/passwd')         # False
proc.sandbox_check('mach-lookup', SANDBOX_FILTER_GLOBAL_NAME, 'com.apple.cfprefsd.daemon')
```

### File descriptors

`fds()` returns a list of `Fd` dataclasses. The subclass tells you the descriptor type: `FileFd` and `UnixFd` (with `path`), `SharedMemoryFd`, `PipeFd`, `KQueueFd`, and `Ipv4TcpFd`, `Ipv6TcpFd`, `Ipv4UdpFd` and `Ipv6UdpFd` (with `local_address`, `local_port`, `remote_address`, `remote_port`):

```
proc = p.processes.get_self()
proc.fds()
[FileFd(fd=0, path='/dev/ttys000'), FileFd(fd=1, path='/dev/ttys000'), ...]
```

### Images, regions and classes

```
proc.images()            # [Image(address=..., path='/usr/lib/dyld'), ...]
proc.app_images()        # only the images inside the .app bundle
proc.regions()           # [Region(region_type=..., start=..., end=..., protection='r-x', ...), ...]
```

Each `Region` has `start`, `end`, `size`, `protection`, `protection_max`, `region_type` and `region_detail`. `loaded_classes()` is an async generator over the Objective-C classes realized in the process, so loop over it with `async for`. A cell that contains `async for` is not rewritten by the console, so `await` any calls inside it yourself:

```
async for cls in proc.loaded_classes():
    print(cls.name, cls.binary_path)
```

### Threads and backtraces

```
threads = proc.threads()         # [ArmThread64 / IntelThread64, ...]
t = threads[0]
t.thread_id
t.get_state()                    # parsed register state
t.suspend()
t.resume()
proc.backtraces()                # one Backtrace (with frames) per thread
```

`t.set_state(state)` writes a register state: change the fields of what `get_state()` returned and pass it back.

`threads()` returns control ports when `proc.task()` is obtainable and the process is not one of Apple's own binaries (`/bin/sleep`, the system apps of iOS). Otherwise the threads are read-only: `get_state()` works, but `set_state()` raises `BadReturnValueError`. The kernel does not allow setting the thread state of Apple's binaries: through a control port it would kill `rpcserver`'s worker instead of returning an error.

### Symbols, Mach ports and memory graphs

```
proc.get_symbol_address('malloc', 'libsystem_malloc.dylib')
proc.get_symbol_image('malloc')  # the Image that exports it
proc.get_memgraph_snapshot()     # memory graph as plist bytes
```

`get_mach_ports()` is an async generator of `MachPortInfo` entries (`name`, `rights`, `kobject`, `exception`, ...). `get_mach_port_cross_ref_info()` shows which process holds the receive right for each of this process's ports. It only sees other tasks' ports when `rpcserver` runs as root.

```
async for port in proc.get_mach_ports(resolve_kobjects=True):
    print(port.name, port.rights, port.kobject)
```

`proc.preferences()` reads and writes the preference domain the way this process resolves it (its own container and uid), for example `proc.preferences().get_dict()`.

## Reading and writing another process's memory

`peek()`, `peek_str()` and `poke()` take an address in the target process. Addresses that come back from `images()`, `regions()` and `vm_allocate()` are `ProcessSymbol` objects. A `ProcessSymbol` is an `int` bound to its process, so you can do arithmetic on it and call `peek()`/`poke()` on it directly:

```
proc = p.processes.get_by_basename('Finder')
base = proc.images()[0].address
proc.peek(base, 4)               # b'\xcf\xfa\xed\xfe'
base.peek(4)                     # the same, through the ProcessSymbol
(base + 0x10).peek(8)

buf = proc.vm_allocate(0x1000)   # allocate memory in the target
buf.poke(b'hello\x00')
buf.peek_str()                   # 'hello'
proc.get_process_symbol(0x100000000)   # wrap any address of the target
proc.vm_protect(buf, 0x1000, 1)        # VM_PROT_* bits: make it read-only
proc.search(b'hello')                  # every address the bytes appear at, as ProcessSymbols
```

`search()` scans every readable region inside `rpcserver`, so nothing is copied to your machine, but on a process with many regions it still takes several seconds.

A `ProcessSymbol` cannot be called. To run code, use a client connected to that process.

Note

Reads use `task_read_for_pid()`, while writes and `vm_allocate()` use `task_for_pid()`. To work on other processes, `rpcserver` must run as root and carry the `task_for_pid-allow` entitlement (included in `ents.plist`). Hardened or platform processes may still refuse.

## Signals and waiting

```
proc.kill()                      # SIGTERM by default
proc.kill(SIGKILL)
p.processes.kill(1234, SIGKILL)  # by pid
p.processes.waitpid(pid, 1)      # WNOHANG: 0 while a child of rpcserver is still running
```

`waitpid()` only works on children of `rpcserver`, and `rpcserver` reaps the children of `p.spawn(..., background=True)` itself. Their exit status is therefore normally lost: once such a child has exited, `waitpid()` raises `BadReturnValueError` (No child processes). A blocking `waitpid(pid)` still returns when the child exits, by raising that error, unless it happens to collect the status before `rpcserver` does. To get one, spawn in the foreground: the wait status is the `error` of the result.

`proc.suspend()` freezes the whole process with `pid_suspend()` until `proc.resume()`. Unlike `SIGSTOP`, the parent is not notified. It needs `rpcserver` to run as root.

`p.processes.disable_watchdog()` kills `watchdogd` once a second in a loop that never returns.

## iOS: launching and dumping apps

On iOS, `launch()` starts an app through BackBoardServices and returns its `Process`. By default it kills any running instance first. It can also disable ASLR, wait for a debugger, or redirect stdout/stderr to a file on the device. It raises `LaunchError` if the app does not start:

```
proc = p.processes.launch('com.apple.calculator')
proc = p.processes.launch('com.example.app', disable_aslr=True, wait_for_debugger=True,
                          stdout='/tmp/app.out', stderr='/tmp/app.err')
```

`dump_app(output_dir)` writes each Mach-O in the app bundle to a local directory, keeping its path relative to the `.app`. For encrypted binaries it copies the decrypted pages from memory and sets `cryptid` to 0, in the same way as frida-ios-dump. Launch the app first so its images are loaded:

```
proc = p.processes.launch('com.example.app')
proc.dump_app('~/dumps/example')
```

See also: [Darwin API](https://doronz88.github.io/rpc-project/latest/api/darwin/#processes), [iOS API](https://doronz88.github.io/rpc-project/latest/api/ios/index.md), [Calling native functions](https://doronz88.github.io/rpc-project/latest/guides/calling-native-functions/index.md).
