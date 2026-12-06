from pathlib import PurePath
from typing import TYPE_CHECKING, Generic

from construct import Array, Container

from rpcclient.clients.darwin._types import DarwinSymbolT_co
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
COPYFILE_ALL = 0xF  # COPYFILE_METADATA | COPYFILE_DATA
COPYFILE_RECURSIVE = 1 << 15
COPYFILE_CLONE = 1 << 24  # clone when the filesystem can, copy otherwise


async def do_stat(client: "DarwinClient[DarwinSymbol]", stat_name: str, filename: "str | PurePath | int") -> Container:
    """Return a stat64 struct for a remote path (or a file descriptor, for fstat64)."""
    async with client.safe_malloc(stat64.sizeof()) as buf:
        err = await client.symbols[stat_name].call(filename, buf)
        if err != 0:
            await client.raise_errno_exception(f"failed to stat(): {filename}")
        return await buf.parse(stat64)


class DarwinFs(Fs["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    async def stat(self, path: str | PurePath) -> Container:
        """Return stat64 info for a remote path."""
        return await do_stat(self._client, "stat64", path)

    async def lstat(self, path: str | PurePath) -> Container:
        """Return lstat64 info for a remote path (does not follow symlinks)."""
        return await do_stat(self._client, "lstat64", path)

    async def fstat(self, fd: int) -> Container:
        """Return stat64 info for a remote file descriptor."""
        return await do_stat(self._client, "fstat64", fd)

    async def setxattr(self, path: str | PurePath, name: str, value: bytes) -> None:
        """set an extended attribute value"""
        count = (await self._client.symbols.setxattr(path, name, value, len(value), 0, 0)).c_int64
        if count == -1:
            await self._client.raise_errno_exception(f"failed to setxattr(): {path}")

    async def removexattr(self, path: str | PurePath, name: str) -> None:
        """remove an extended attribute value"""
        count = (await self._client.symbols.removexattr(path, name, 0)).c_int64
        if count == -1:
            await self._client.raise_errno_exception(f"failed to removexattr(): {path}")

    async def listxattr(self, path: str | PurePath) -> list[str]:
        """list extended attribute names"""
        max_buf_len = 1024
        async with self._client.safe_malloc(max_buf_len) as xattributes_names:
            count = (await self._client.symbols.listxattr(path, xattributes_names, max_buf_len, 0)).c_int64
            if count == -1:
                await self._client.raise_errno_exception(f"failed to listxattr(): {path}")
            return [s.decode() for s in (await xattributes_names.peek(count)).split(b"\x00")[:-1]]

    async def getxattr(self, path: str | PurePath, name: str) -> bytes:
        """get an extended attribute value"""
        max_buf_len = 1024
        async with self._client.safe_malloc(max_buf_len) as value:
            count = (await self._client.symbols.getxattr(path, name, value, max_buf_len, 0, 0)).c_int64
            if count == -1:
                await self._client.raise_errno_exception(f"failed to getxattr(): {path}")
            return await value.peek(count)

    async def dictxattr(self, path: str | PurePath) -> dict[str, bytes]:
        """get a dictionary of all extended attributes"""
        result = {}
        for k in await self.listxattr(path):
            result[k] = await self.getxattr(path, k)
        return result

    async def statfs(self, path: str | PurePath) -> Container:
        async with self._client.safe_malloc(statfs64.sizeof()) as buf:
            if await self._client.symbols.statfs64(path, buf) != 0:
                await self._client.raise_errno_exception(f"statfs failed for: {path}")
            return await buf.parse(statfs64)

    async def entitlements(self, path: str | PurePath) -> dict:
        """Return the entitlements a binary or bundle is signed with ({} if it has none)."""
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

    async def mounts(self) -> list[Container]:
        """Return the statfs of every mounted filesystem."""
        count = (await self._client.symbols.getfsstat64(0, 0, MNT_NOWAIT)).c_int32 + 8  # slack for new mounts
        size = count * statfs64.sizeof()
        async with self._client.safe_malloc(size) as buf:
            count = (await self._client.symbols.getfsstat64(buf, size, MNT_NOWAIT)).c_int32
            if count < 0:
                await self._client.raise_errno_exception("getfsstat failed")
            return list(Array(count, statfs64).parse(await buf.peek(count * statfs64.sizeof())))

    async def clonefile(self, src: str | PurePath, dst: str | PurePath, flags: int = 0) -> None:
        """Create `dst` as a copy-on-write clone of `src` (same APFS volume only)."""
        if (await self._client.symbols.clonefile(src, dst, flags)).c_int32 != 0:
            await self._client.raise_errno_exception(f"clonefile failed: {src} -> {dst}")

    async def copyfile(self, src: str | PurePath, dst: str | PurePath, flags: int = COPYFILE_ALL) -> None:
        """Copy `src` to `dst` on the remote, with its metadata. See COPYFILE_* for `flags`."""
        if (await self._client.symbols.copyfile(src, dst, 0, flags)).c_int32 != 0:
            await self._client.raise_errno_exception(f"copyfile failed: {src} -> {dst}")

    async def get_protection_class(self, path: str | PurePath) -> int:
        """Return the data protection class of a file (1 is class A, 2 is B, ...)."""
        async with await self.open(path, "r") as f:
            return await f.fcntl(F_GETPROTECTIONCLASS)

    async def set_protection_class(self, path: str | PurePath, protection_class: int) -> None:
        """Set the data protection class of a file."""
        async with await self.open(path, "r") as f:
            await f.fcntl(F_SETPROTECTIONCLASS, protection_class)

    async def chflags(self, path: str | PurePath, flags: int = 0) -> None:
        """Set BSD file flags on a remote path."""
        if (await self._client.symbols.chflags(path, flags)) != 0:
            await self._client.raise_errno_exception(f"chflags failed for: {path}")
