from pathlib import PurePath
from typing import TYPE_CHECKING, Generic

from bytestruct import Array

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.consts import (
    COPYFILE_ALL,
    COPYFILE_CLONE,  # noqa: F401  (was defined here)
    COPYFILE_RECURSIVE,  # noqa: F401
)
from rpcclient.clients.darwin.structs import stat64, statfs64
from rpcclient.core.subsystems.fs import Fs
from rpcclient.exceptions import BadReturnValueError


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient
    from rpcclient.clients.darwin.symbol import DarwinSymbol


kSecCSRequirementInformation = 1 << 2  # the flag that makes the signing information carry entitlements
MNT_NOWAIT = 2
F_GETPROTECTIONCLASS = 63
F_SETPROTECTIONCLASS = 64


async def do_stat(client: "DarwinClient[DarwinSymbol]", stat_name: str, filename: "str | PurePath | int") -> stat64:
    """Return a stat64 struct for a remote path (or a file descriptor, for fstat64)."""
    async with client.safe_malloc(stat64.SIZE) as buf:
        err = await client.symbols[stat_name].call(filename, buf)
        if err != 0:
            await client.raise_errno_exception(f"failed to stat(): {filename}")
        return await buf.parse(stat64)


class DarwinFs(Fs["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    async def stat(self, path: str | PurePath) -> stat64:
        """Return stat64 info for a remote path.

        ```python
        st = p.fs.stat("/tmp/demo/hello.txt")
        print(st.st_size, st.st_uid, oct(st.st_mode))  # 11 0 0o100755
        ```
        """
        return await do_stat(self._client, "stat64", path)

    async def lstat(self, path: str | PurePath) -> stat64:
        """Return lstat64 info for a remote path (does not follow symlinks).

        ```python
        oct(p.fs.lstat("/tmp/demo/link").st_mode)  # '0o120755', the symlink
        oct(p.fs.stat("/tmp/demo/link").st_mode)  # '0o100755', the file it points to
        ```
        """
        return await do_stat(self._client, "lstat64", path)

    async def fstat(self, fd: int) -> stat64:
        """Return stat64 info for a remote file descriptor.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        p.fs.fstat(f.fd).st_size  # 11
        f.deallocate()
        ```
        """
        return await do_stat(self._client, "fstat64", fd)

    async def setxattr(self, path: str | PurePath, name: str, value: bytes) -> None:
        """set an extended attribute value

        ```python
        p.fs.setxattr("/tmp/demo/hello.txt", "com.example.tag", b"blue")
        ```
        """
        count = (await self._client.symbols.setxattr(path, name, value, len(value), 0, 0)).c_int64
        if count == -1:
            await self._client.raise_errno_exception(f"failed to setxattr(): {path}")

    async def removexattr(self, path: str | PurePath, name: str) -> None:
        """remove an extended attribute value

        ```python
        p.fs.setxattr("/tmp/demo/hello.txt", "com.example.tag", b"blue")
        p.fs.removexattr("/tmp/demo/hello.txt", "com.example.tag")
        p.fs.listxattr("/tmp/demo/hello.txt")  # []
        ```
        """
        count = (await self._client.symbols.removexattr(path, name, 0)).c_int64
        if count == -1:
            await self._client.raise_errno_exception(f"failed to removexattr(): {path}")

    async def listxattr(self, path: str | PurePath) -> list[str]:
        """list extended attribute names

        ```python
        p.fs.setxattr("/tmp/demo/hello.txt", "com.example.tag", b"blue")
        p.fs.listxattr("/tmp/demo/hello.txt")  # ['com.example.tag']
        ```
        """
        max_buf_len = 1024
        async with self._client.safe_malloc(max_buf_len) as xattributes_names:
            count = (await self._client.symbols.listxattr(path, xattributes_names, max_buf_len, 0)).c_int64
            if count == -1:
                await self._client.raise_errno_exception(f"failed to listxattr(): {path}")
            return [s.decode() for s in (await xattributes_names.peek(count)).split(b"\x00")[:-1]]

    async def getxattr(self, path: str | PurePath, name: str) -> bytes:
        """get an extended attribute value

        ```python
        p.fs.setxattr("/tmp/demo/hello.txt", "com.example.tag", b"blue")
        p.fs.getxattr("/tmp/demo/hello.txt", "com.example.tag")  # b'blue'
        ```
        """
        max_buf_len = 1024
        async with self._client.safe_malloc(max_buf_len) as value:
            count = (await self._client.symbols.getxattr(path, name, value, max_buf_len, 0, 0)).c_int64
            if count == -1:
                await self._client.raise_errno_exception(f"failed to getxattr(): {path}")
            return await value.peek(count)

    async def dictxattr(self, path: str | PurePath) -> dict[str, bytes]:
        """get a dictionary of all extended attributes

        ```python
        p.fs.setxattr("/tmp/demo/hello.txt", "com.example.tag", b"blue")
        p.fs.dictxattr("/tmp/demo/hello.txt")  # {'com.example.tag': b'blue'}
        ```
        """
        result = {}
        for k in await self.listxattr(path):
            result[k] = await self.getxattr(path, k)
        return result

    async def statfs(self, path: str | PurePath) -> statfs64:
        """Return the statfs of the filesystem that holds `path`.

        ```python
        info = p.fs.statfs("/tmp/demo")
        print(info.f_fstypename, info.f_mntonname, info.f_bavail * info.f_bsize)  # apfs /private/var 8652562432
        ```
        """
        async with self._client.safe_malloc(statfs64.SIZE) as buf:
            if await self._client.symbols.statfs64(path, buf) != 0:
                await self._client.raise_errno_exception(f"statfs failed for: {path}")
            return await buf.parse(statfs64)

    async def entitlements(self, path: str | PurePath) -> dict:
        """Return the entitlements a binary or bundle is signed with ({} if it has none).

        ```python
        entitlements = p.fs.entitlements("/usr/libexec/trustd")
        entitlements["com.apple.private.necp.match"]  # True
        p.fs.entitlements("/tmp/demo/hello.txt")  # {}
        ```
        """
        path = str(path)
        symbols = self._client.symbols
        url = await symbols.CFURLCreateFromFileSystemRepresentation(0, path, len(path.encode()), 0)
        async with self._client.safe_calloc(16) as out:
            try:
                if status := (await symbols.SecStaticCodeCreateWithPath(url, 0, out)).c_int32:
                    raise BadReturnValueError(f"SecStaticCodeCreateWithPath({path!r}) failed: {status}")
                status = (
                    await symbols.SecCodeCopySigningInformation(
                        await out.getindex(0), kSecCSRequirementInformation, out + 8
                    )
                ).c_int32
                if status:
                    raise BadReturnValueError(f"SecCodeCopySigningInformation({path!r}) failed: {status}")
                info = await out.getindex(1)
                entitlements = await symbols.CFDictionaryGetValue(info, await self._client.cf("entitlements-dict"))
                return await entitlements.py(dict) if entitlements else {}
            finally:
                for ref in (url, await out.getindex(0), await out.getindex(1)):
                    if ref:
                        await symbols.CFRelease(ref)

    async def mounts(self) -> list[statfs64]:
        """Return the statfs of every mounted filesystem.

        ```python
        for mount in p.fs.mounts():
            print(mount.f_mntfromname, mount.f_mntonname, mount.f_fstypename)  # /dev/disk1s1 / apfs
        ```
        """
        count = (await self._client.symbols.getfsstat64(0, 0, MNT_NOWAIT)).c_int32 + 8  # slack for new mounts
        size = count * statfs64.SIZE
        async with self._client.safe_malloc(size) as buf:
            count = (await self._client.symbols.getfsstat64(buf, size, MNT_NOWAIT)).c_int32
            if count < 0:
                await self._client.raise_errno_exception("getfsstat failed")
            return Array(statfs64, count).parse(await buf.peek(count * statfs64.SIZE))

    async def clonefile(self, src: str | PurePath, dst: str | PurePath, flags: int = 0) -> None:
        """Create `dst` as a copy-on-write clone of `src` (same APFS volume only).

        ```python
        p.fs.clonefile("/tmp/demo/hello.txt", "/tmp/demo/clone.txt")
        p.fs.read_file("/tmp/demo/clone.txt")  # b'hello world'
        ```
        """
        if (await self._client.symbols.clonefile(src, dst, flags)).c_int32 != 0:
            await self._client.raise_errno_exception(f"clonefile failed: {src} -> {dst}")

    async def copyfile(self, src: str | PurePath, dst: str | PurePath, flags: int = COPYFILE_ALL) -> None:
        """Copy `src` to `dst` on the remote, with its metadata. See COPYFILE_* for `flags`.

        ```python
        p.fs.copyfile("/tmp/demo/sub", "/tmp/demo/sub-copy", COPYFILE_ALL | COPYFILE_RECURSIVE)
        p.fs.listdir("/tmp/demo/sub-copy")  # ['inner.txt']
        ```
        """
        if (await self._client.symbols.copyfile(src, dst, 0, flags)).c_int32 != 0:
            await self._client.raise_errno_exception(f"copyfile failed: {src} -> {dst}")

    async def get_protection_class(self, path: str | PurePath) -> int:
        """Return the data protection class of a file (1 is class A, 2 is B, ...).

        ```python
        p.fs.get_protection_class("/tmp/demo/hello.txt")  # 4 (class D) for a new file in /tmp on iOS
        ```
        """
        async with await self.open(path, "r") as f:
            return await f.fcntl(F_GETPROTECTIONCLASS)

    async def set_protection_class(self, path: str | PurePath, protection_class: int) -> None:
        """Set the data protection class of a file.

        ```python
        p.fs.set_protection_class("/tmp/demo/hello.txt", 3)
        p.fs.get_protection_class("/tmp/demo/hello.txt")  # 3
        ```
        """
        async with await self.open(path, "r") as f:
            await f.fcntl(F_SETPROTECTIONCLASS, protection_class)

    async def chflags(self, path: str | PurePath, flags: int = 0) -> None:
        """Set BSD file flags on a remote path.

        ```python
        p.fs.chflags("/tmp/demo/hello.txt", UF_HIDDEN)
        p.fs.stat("/tmp/demo/hello.txt").st_flags == UF_HIDDEN  # True
        p.fs.chflags("/tmp/demo/hello.txt")  # clear the flags again
        ```
        """
        if (await self._client.symbols.chflags(path, flags)) != 0:
            await self._client.raise_errno_exception(f"chflags failed for: {path}")
