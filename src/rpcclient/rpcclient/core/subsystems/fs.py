import abc
import contextlib
import inspect
import logging
import os
import posixpath
import random
import stat
import struct
import sys
import tempfile
from collections.abc import AsyncGenerator, Callable, Collection
from contextlib import asynccontextmanager
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal
from typing_extensions import Buffer, Self

from rpcclient.clients.darwin.structs import MAXPATHLEN
from rpcclient.core._types import ClientBound, ClientT_co
from rpcclient.core.allocated import Allocated
from rpcclient.core.structs.consts import (
    DT_DIR,
    DT_LNK,
    DT_REG,
    DT_UNKNOWN,
    O_CREAT,
    O_RDONLY,
    O_RDWR,
    O_TRUNC,
    O_WRONLY,
    R_OK,
    S_IFDIR,
    S_IFLNK,
    S_IFMT,
    S_IFREG,
    SEEK_CUR,
)
from rpcclient.core.structs.generic import RecordT
from rpcclient.exceptions import (
    ArgumentError,
    BadReturnValueError,
    RpcFileExistsError,
    RpcFileNotFoundError,
    RpcIsADirectoryError,
)
from rpcclient.utils import cached_async_method


if TYPE_CHECKING:
    from rpcclient.core.symbol import Symbol


logger = logging.getLogger(__name__)


class DirEntry(ClientBound[ClientT_co]):
    def __init__(self, path, entry, client: ClientT_co) -> None:
        self._path = path
        self._entry = entry
        self._client = client
        self._stat = None

    @property
    def name(self) -> str:
        """The entry's file name, without its directory.

        ```python
        sorted(entry.name for entry in p.fs.scandir("/tmp/demo"))  # ['hello.txt', 'link', 'sub']
        ```
        """
        return self._entry.d_name

    @property
    def path(self) -> str:
        """The entry's path: the scanned directory joined with `name`.

        ```python
        [entry.path for entry in p.fs.scandir("/tmp/demo/sub")]  # ['/tmp/demo/sub/inner.txt']
        ```
        """
        return posixpath.join(self._path, self.name)

    def inode(self):
        """Return inode of the entry; cached per entry.

        ```python
        {entry.name: entry.inode() for entry in p.fs.scandir("/tmp/demo")}
        ```
        """
        return self._entry.d_inode

    async def is_dir(self, *, follow_symlinks=True) -> bool:
        """Return True if the entry is a directory; cached per entry.

        ```python
        [entry.name for entry in p.fs.scandir("/tmp/demo") if entry.is_dir()]  # ['sub']
        ```
        """
        return await self._test_mode(follow_symlinks, S_IFDIR)

    async def is_file(self, *, follow_symlinks: bool = True):
        """Return True if the entry is a file; cached per entry.

        ```python
        sorted(e.name for e in p.fs.scandir("/tmp/demo") if e.is_file())  # ['hello.txt', 'link']
        sorted(e.name for e in p.fs.scandir("/tmp/demo") if e.is_file(follow_symlinks=False))  # ['hello.txt']
        ```
        """
        return await self._test_mode(follow_symlinks, S_IFREG)

    async def is_symlink(self) -> bool:
        """Return True if the entry is a symbolic link; cached per entry.

        ```python
        [entry.name for entry in p.fs.scandir("/tmp/demo") if entry.is_symlink()]  # ['link']
        ```
        """
        if self._entry.d_type != DT_UNKNOWN:
            return self._entry.d_type == DT_LNK
        else:
            return await self._test_mode(False, S_IFLNK)

    async def stat(self, *, follow_symlinks: bool = True):
        """Return stat_result object for the entry; cached per entry.

        ```python
        for entry in p.fs.scandir("/tmp/demo"):
            print(entry.name, entry.stat().st_size, entry.stat(follow_symlinks=False).st_size)  # link 11 9
        ```
        """
        if not follow_symlinks:
            return await self._get_lstat()
        if self._stat is None:
            if await self.is_symlink():
                self._stat = await self._fetch_stat(True)
            else:
                self._stat = await self._get_lstat()
        return self._stat

    async def _test_mode(self, follow_symlinks, mode) -> bool:
        is_symlink = self._entry.d_type == DT_LNK
        need_stat = self._entry.d_type == DT_UNKNOWN or (follow_symlinks and is_symlink)
        if not need_stat:
            d_types = {S_IFLNK: DT_LNK, S_IFDIR: DT_DIR, S_IFREG: DT_REG}
            return self._entry.d_type == d_types[mode]
        else:
            try:
                st_mode = (await self.stat(follow_symlinks=follow_symlinks)).st_mode
            except RpcFileNotFoundError:
                return False  # a dangling symlink, as in os.DirEntry
            if not st_mode:
                await self._client.raise_errno_exception(f"failed to stat(): {self.path}")
            return (st_mode & S_IFMT) == mode

    @cached_async_method
    async def _get_lstat(self):
        return await self._fetch_stat(False)

    async def _fetch_stat(self, follow_symlinks):
        result = self._entry.stat
        if not follow_symlinks:
            result = self._entry.lstat

        if result.errno != 0:
            await self._client.set_errno(result.errno)
            await self._client.raise_errno_exception(f"failed to stat: {self._entry.d_name}")
        return result

    def __repr__(self):
        return f"<{self.__class__.__name__} name={self.name!r}>"


class File(Allocated[ClientT_co]):
    CHUNK_SIZE = 1024 * 64

    def __init__(self, client: ClientT_co, fd: int) -> None:
        """
        :param rpcclient.client.client.Client client:
        :param fd:
        """
        super().__init__()
        self._client = client
        self.fd: int = fd

    async def _deallocate(self) -> None:
        """Close the remote file descriptor."""
        fd = (await self._client.symbols.close(self.fd)).c_int32
        if fd < 0:
            await self._client.raise_errno_exception(f"failed to close fd: {fd}")

    async def seek(self, offset: int, whence: int) -> int:
        """Seek the remote file descriptor and return the resulting offset.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.seek(6, SEEK_SET)  # 6
        f.read()  # b'world'
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.lseek(self.fd, offset, whence)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"failed to lseek fd: {self.fd}")
        return err

    async def tell(self) -> int:
        """Return the current offset of the remote file descriptor.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.read(5)
        f.tell()  # 5
        f.deallocate()
        ```
        """
        return await self.seek(0, SEEK_CUR)

    async def _write(self, buf: bytes) -> int:
        """Write bytes to the remote file descriptor."""
        n = (await self._client.symbols.write(self.fd, buf, len(buf))).c_int64
        if n < 0:
            await self._client.raise_errno_exception(f"failed to write on fd: {self.fd}")
        return n

    async def write(self, buf: bytes) -> int:
        """Write the full buffer, retrying until all bytes are written. Return the number of bytes written.

        ```python
        f = p.fs.open("/tmp/demo/new.txt", "w")
        f.write(b"hello world")  # 11
        f.deallocate()
        ```
        """
        total = len(buf)
        while buf:
            err = await self._write(buf)
            buf = buf[err:]
        return total

    async def _read(self, buf: "Symbol", size: int) -> bytes:
        """read file at remote"""
        err = (await self._client.symbols.read(self.fd, buf, size)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"read() failed for fd: {self.fd}")
        return await buf.peek(err)

    async def read_using_chunk(self, chunk: "Symbol", chunk_size: int, size: int) -> bytes:
        """Read up to `size` bytes (-1: until EOF) through `chunk`, a remote buffer of `chunk_size` bytes.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        chunk = p.symbols.malloc(0x1000)
        f.read_using_chunk(chunk, 0x1000, -1)  # b'hello world'
        p.symbols.free(chunk)
        f.deallocate()
        ```
        """
        buf = b""
        while size == -1 or len(buf) < size:
            read_chunk = await self._read(chunk, chunk_size)
            if not read_chunk:
                # EOF
                break
            buf += read_chunk
        return buf

    async def read(self, size: int = -1, chunk_size: int = CHUNK_SIZE, chunk: "Symbol | None" = None) -> bytes:
        """read file at remote

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.read(5)  # b'hello'
        f.read()  # b' world'
        f.deallocate()
        ```
        """
        if size != -1 and size < chunk_size:
            chunk_size = size

        if chunk:
            return await self.read_using_chunk(chunk, chunk_size, size)
        else:
            async with self._client.safe_malloc(chunk_size) as temp_chunk:
                return await self.read_using_chunk(temp_chunk, chunk_size, size)

    async def pread(self, length: int, offset: int) -> bytes:
        """call pread() at remote

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.pread(5, 6)  # b'world'
        f.deallocate()
        ```
        """
        async with self._client.safe_malloc(length) as buf:
            err = (await self._client.symbols.pread(self.fd, buf, length, offset)).c_int64
            if err < 0:
                await self._client.raise_errno_exception(f"pread() failed for fd: {self.fd}")
            return await buf.peek(err)

    async def pwrite(self, buf: bytes, offset: int) -> None:
        """call pwrite() at remote

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r+")
        f.pwrite(b"W", 6)
        f.read()  # b'hello World'
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.pwrite(self.fd, buf, len(buf), offset)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"pwrite() failed for fd: {self.fd}")

    async def fdatasync(self) -> None:
        """Flush the file's data to disk (fdatasync() at remote).

        ```python
        f = p.fs.open("/tmp/demo/new.txt", "w")
        f.write(b"hello world")
        f.fdatasync()
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.fdatasync(self.fd)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"fdatasync() failed for fd: {self.fd}")

    async def fsync(self) -> None:
        """Flush the file's data and metadata to disk (fsync() at remote).

        ```python
        f = p.fs.open("/tmp/demo/new.txt", "w")
        f.write(b"hello world")
        f.fsync()
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.fsync(self.fd)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"fsync() failed for fd: {self.fd}")

    async def flock(self, operation: int) -> None:
        """Apply or clear an advisory lock on the remote file descriptor.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.flock(LOCK_EX)
        f.flock(LOCK_UN)
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.flock(self.fd, operation)).c_int32
        if err < 0:
            await self._client.raise_errno_exception(f"flock() failed for fd: {self.fd}")

    async def stat(self) -> Any:
        """Return stat info for the open file.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        f.stat().st_size  # 11
        f.deallocate()
        ```
        """
        return await self._client.fs.fstat(self.fd)

    async def truncate(self, length: int = 0) -> None:
        """Truncate or extend the open file to `length` bytes.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r+")
        f.truncate(5)
        f.read()  # b'hello'
        f.deallocate()
        ```
        """
        if (await self._client.symbols.ftruncate(self.fd, length)).c_int32 < 0:
            await self._client.raise_errno_exception(f"ftruncate() failed for fd: {self.fd}")

    async def fcntl(self, cmd: int, arg: "int | Symbol" = 0) -> int:
        """call fcntl() at remote and return its result

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        bool(f.fcntl(F_GETFL) & O_NONBLOCK)  # False
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.fcntl(self.fd, cmd, arg, va_list_index=2)).c_int32
        if err < 0:
            await self._client.raise_errno_exception(f"fcntl({cmd}) failed for fd: {self.fd}")
        return err

    async def dup(self) -> int:
        """Duplicate the remote file descriptor (dup() at remote) and return the new one.

        ```python
        f = p.fs.open("/tmp/demo/hello.txt", "r")
        fd = f.dup()
        p.symbols.close(fd)
        f.deallocate()
        ```
        """
        err = (await self._client.symbols.dup(self.fd)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"dup() failed for fd: {self.fd}")
        return err

    def __repr__(self):
        return f"<{self.__class__.__name__} FD:{self.fd}>"

    async def parse(self, struct: type[RecordT]) -> RecordT:
        """Read a fixed-size record from the file.

        ```python
        from rpcclient.clients.darwin.structs import timeval
        p.fs.write_file("/tmp/demo/tv.bin", timeval(tv_sec=5, tv_usec=0).build())
        f = p.fs.open("/tmp/demo/tv.bin", "r")
        f.parse(timeval)  # timeval(tv_sec=5, tv_usec=0)
        f.deallocate()
        ```
        """
        return struct.parse(await self.read(struct.SIZE))


class RemotePath(PurePosixPath, ClientBound[ClientT_co]):
    def __init__(self, *args: str | os.PathLike[str], client: ClientT_co) -> None:
        if sys.version_info < (3, 12):
            super().__init__()
        else:
            super().__init__(*args)  # solution from python3.12 since signature has changed
        self._path: str = posixpath.join(*args)
        self._client = client

    if sys.version_info < (3, 12):
        # this will not be needed once python3.11 is deprecated since it is now possible to subclass normally
        def __new__(cls, *args: str | os.PathLike[str], client: ClientT_co) -> Self:
            return super().__new__(cls, *args)

        def _make_child(self, args) -> Self:
            return self.with_segments(self, *args)

        # Before 3.12, pathlib builds every derived path with `_from_parsed_parts`, which skips `__init__`: the
        # result has no client. Rebuild those through with_segments().
        def _rebound(self, path: PurePosixPath) -> Self:
            return self.with_segments(str(path))

        @property
        def parent(self) -> Self:
            return self._rebound(PurePosixPath(str(self)).parent)

        @property
        def parents(self) -> "tuple[Self, ...]":  # pyright: ignore[reportIncompatibleMethodOverride]
            return tuple(self._rebound(parent) for parent in PurePosixPath(str(self)).parents)

        def with_name(self, name: str) -> Self:
            return self._rebound(PurePosixPath(str(self)).with_name(name))

        def with_suffix(self, suffix: str) -> Self:
            return self._rebound(PurePosixPath(str(self)).with_suffix(suffix))

        def relative_to(self, *other: "str | os.PathLike[str]") -> Self:  # pyright: ignore[reportIncompatibleMethodOverride]
            return self._rebound(PurePosixPath(str(self)).relative_to(*other))

    def with_segments(self, *pathsegments: str | os.PathLike[str]) -> Self:
        """Build a path of the same type, bound to the same client (pathlib calls it for `/`, `.parent`, ...).

        ```python
        p.fs.remote_path("/tmp").with_segments("/tmp/demo", "hello.txt")  # RemotePath('/tmp/demo/hello.txt')
        ```
        """
        return type(self)(*pathsegments, client=self._client)

    async def absolute(self) -> Self:
        """Return the path made absolute against the remote working directory.

        ```python
        p.fs.chdir("/usr")
        p.fs.remote_path("lib").absolute()  # RemotePath('/usr/lib')
        ```
        """
        if self.is_absolute():
            return self
        return self.with_segments(await self._client.fs.pwd(), self)

    async def chmod(self, mode: int) -> None:
        """Change the mode bits of the path.

        ```python
        path = p.fs.remote_path("/tmp/demo/hello.txt")
        path.chmod(0o600)
        oct(path.stat().st_mode)  # '0o100600'
        ```
        """
        return await self._client.fs.chmod(self._path, mode)

    async def readlink(self) -> Self:
        """Return the path a symbolic link points to.

        ```python
        p.fs.remote_path("/tmp/demo/link").readlink()  # RemotePath('/tmp/demo/hello.txt')
        ```
        """
        return self.with_segments(await self._client.fs.readlink(self._path))

    async def exists(self) -> bool:
        """Return True if the path exists.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").exists()  # True
        p.fs.remote_path("/tmp/demo/missing").exists()  # False
        ```
        """
        try:
            await self.stat()
        except Exception:
            return False
        return True

    async def is_dir(self) -> bool:
        """Return True if the path is a directory.

        ```python
        p.fs.remote_path("/tmp/demo").is_dir()  # True
        p.fs.remote_path("/tmp/demo/hello.txt").is_dir()  # False
        ```
        """
        return ((await self.stat()).st_mode & S_IFMT) == S_IFDIR

    async def is_file(self) -> bool:
        """Return True if the path is a regular file.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").is_file()  # True
        p.fs.remote_path("/tmp/demo").is_file()  # False
        ```
        """
        return await self._client.fs.is_file(self._path)

    async def is_symlink(self) -> bool:
        """Return True if the path is a symbolic link.

        ```python
        p.fs.remote_path("/tmp/demo/link").is_symlink()  # True
        p.fs.remote_path("/tmp/demo/hello.txt").is_symlink()  # False
        ```
        """
        return await self._client.fs.is_symlink(self._path)

    async def lstat(self) -> Any:
        """Return stat info for the path itself, without following a symbolic link.

        ```python
        p.fs.remote_path("/tmp/demo/link").lstat().st_size  # 9, the length of the link target "hello.txt"
        ```
        """
        return await self._client.fs.lstat(self._path)

    async def mkdir(self, mode: int = 0o777, parents: bool = False, exist_ok: bool = False) -> None:
        """Create the directory, optionally with its missing parents.

        ```python
        p.fs.remote_path("/tmp/demo/a/b").mkdir(parents=True, exist_ok=True)
        ```
        """
        await self._client.fs.mkdir(self._path, mode, parents=parents, exist_ok=exist_ok)

    async def read_bytes(self) -> bytes:
        """Return the content of the file.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").read_bytes()  # b'hello world'
        ```
        """
        async with await self.open("r") as f:
            return await f.read()

    async def read_text(self, encoding: str = "utf-8") -> str:
        """Return the content of the file, decoded.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").read_text()  # 'hello world'
        ```
        """
        return (await self.read_bytes()).decode(encoding)

    async def stat(self) -> Any:
        """Return stat info for the path, following symbolic links.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").stat().st_size  # 11
        ```
        """
        return await self._client.fs.stat(self._path)

    async def symlink_to(self, target: str | PurePath, target_is_directory: Literal[False] = False) -> None:
        """Make this path a symbolic link to `target`.

        ```python
        p.fs.remote_path("/tmp/demo/link2").symlink_to("hello.txt")  # /tmp/demo/link2 -> hello.txt
        ```
        """
        await self._client.fs.symlink(target, self._path)

    async def write_bytes(self, data: Buffer) -> int:
        """Write `data` to the file, creating or truncating it. Return the number of bytes written.

        ```python
        p.fs.remote_path("/tmp/demo/data.bin").write_bytes(b"hello")  # 5
        ```
        """
        async with await self.open("w") as f:
            return await f.write(bytes(data))

    async def write_text(self, data: str, encoding: str = "utf-8") -> int:
        """Write `data`, encoded, to the file, creating or truncating it. Return the number of bytes written.

        ```python
        p.fs.remote_path("/tmp/demo/note.txt").write_text("hello")  # 5
        ```
        """
        return await self.write_bytes(data.encode(encoding))

    async def open(self, mode: str = "r", access: int = 0o777) -> File[ClientT_co]:
        """Open the path and return a `File`. See `Fs.open` for the modes.

        ```python
        f = p.fs.remote_path("/tmp/demo/hello.txt").open("r")
        f.read()  # b'hello world'
        f.deallocate()
        ```
        """
        return await self._client.fs.open(self._path, mode, access)

    async def rename(self, target: str | PurePath) -> Self:
        """Rename the path to `target` and return the new path.

        ```python
        p.fs.remote_path("/tmp/demo/hello.txt").rename("/tmp/demo/renamed.txt")  # RemotePath('/tmp/demo/renamed.txt')
        ```
        """
        await self._client.fs.rename(self._path, target)
        return self.with_segments(target)

    async def unlink(self) -> None:
        """Remove the file or symbolic link.

        ```python
        p.fs.remote_path("/tmp/demo/link").unlink()
        ```
        """
        await self._client.fs.remove(self._path)

    async def rmdir(self) -> None:
        """Remove the directory, which must be empty.

        ```python
        path = p.fs.remote_path("/tmp/demo/empty")
        path.mkdir()
        path.rmdir()
        ```
        """
        await self._client.fs.remove(self._path)

    async def iterdir(self) -> AsyncGenerator[Self]:
        """Yield a path for every entry of the directory.

        ```python
        async for child in p.fs.remote_path("/tmp/demo").iterdir():
            print(child)  # /tmp/demo/hello.txt
        ```
        """
        for entry in await self._client.fs.listdir(self._path):
            yield self / entry

    async def touch(self, mode: int = 438, exist_ok: bool = True) -> None:
        """Create the file if it is missing. With `exist_ok=False`, raise FileExistsError if it is there.

        ```python
        p.fs.remote_path("/tmp/demo/empty.txt").touch()
        ```
        """
        try:
            return await self._client.fs.touch(self._path, mode, exist_ok)
        except RpcFileExistsError as e:
            raise FileExistsError() from e

    async def remove(self, recursive: bool = False, force: bool = False) -> None:
        """Remove the current path from the filesystem.

        ```python
        p.fs.remote_path("/tmp/demo/sub").remove(recursive=True)
        ```

        :param recursive:
        :param force:
        """
        try:
            await self._client.fs.lstat(self._path)  # not exists(): a dangling symlink is there to remove
        except RpcFileNotFoundError:
            return
        await self._client.fs.remove(self._path, recursive=recursive, force=force)


class RemoteTemporaryDir(RemotePath[ClientT_co]):
    """Temporary directory on the remote device"""

    _deleted: bool = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.deallocate()

    async def deallocate(self) -> None:
        """Remove the directory and everything in it. Leaving `async with` calls it.

        ```python
        temp_dir = p.fs.remote_temp_dir("/tmp/demo")
        (temp_dir / "scratch.bin").write_bytes(bytes(16))
        temp_dir.deallocate()
        temp_dir.exists()  # False
        ```
        """
        if not self._deleted:
            await self.remove(recursive=True, force=True)
            self._deleted = True


async def _do_path_op(op: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke ``op`` which may be a sync ``pathlib.Path`` method or an async ``RemotePath`` method.

    Returns the (awaited, if necessary) result. Typed as ``Any`` because ``op`` is a sync-or-async
    union and the concrete return type can't be expressed statically.
    """
    result = op(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


class Fs(ClientBound[ClientT_co], abc.ABC):
    """filesystem utils"""

    def __init__(self, client: ClientT_co) -> None:
        self._client = client

    async def _cp_dir(
        self,
        source: Path | RemotePath[ClientT_co],
        dest: Path | RemotePath[ClientT_co],
        force: bool,
    ) -> None:
        if not await _do_path_op(dest.exists):
            await _do_path_op(dest.mkdir, (await _do_path_op(source.lstat)).st_mode)

        if isinstance(source, Path):

            async def _make_async_gen() -> AsyncGenerator[Path]:
                for file in source.iterdir():
                    yield file

            files = _make_async_gen()
        else:
            files = source.iterdir()

        async for src_file in files:
            dest_file = dest / src_file.name

            src_lstat = await _do_path_op(src_file.lstat)
            if stat.S_ISDIR(src_lstat.st_mode):
                await self._cp_dir(src_file, dest_file, force)
            elif stat.S_ISLNK(src_lstat.st_mode):
                # exists() follows the link: only lstat sees a link that is already there
                try:
                    await _do_path_op(dest_file.lstat)
                except (FileNotFoundError, RpcFileNotFoundError):
                    pass
                else:
                    if not force:
                        continue
                    await _do_path_op(dest_file.unlink)
                if isinstance(src_file, RemotePath):
                    target = await self.readlink(src_file, absolute=False)
                else:
                    target = os.readlink(src_file)
                await _do_path_op(dest_file.symlink_to, target)
            elif await _do_path_op(dest_file.exists) and not force:
                pass
            else:
                await _do_path_op(dest_file.write_bytes, await _do_path_op(src_file.read_bytes))

    async def cp(
        self,
        sources: Collection[Path] | Collection[RemotePath[ClientT_co]],
        dest: Path | RemotePath[ClientT_co],
        recursive: bool,
        force: bool,
    ) -> None:
        """Copy `sources` to `dest`. Each is a local `pathlib.Path` or a `RemotePath`; `pull` and `push` wrap this.

        ```python
        source = p.fs.remote_path("/tmp/demo/hello.txt")
        p.fs.cp([source], p.fs.remote_path("/tmp/demo/copy.txt"), recursive=False, force=True)
        ```
        """
        dest_exists = await _do_path_op(dest.exists)
        is_dest_dir = dest_exists and await _do_path_op(dest.is_dir)

        if (not dest_exists or not is_dest_dir) and (len(sources) > 1):
            raise ArgumentError(f"target {dest} is not a directory")

        if recursive and not dest_exists:
            try:
                await _do_path_op(dest.mkdir, 0o777)
            except Exception:
                if not await _do_path_op(dest.exists):
                    raise

        for source in sources:
            if not await _do_path_op(source.exists):
                raise ArgumentError(f"cannot stat {source}: No such file or directory")

            if await _do_path_op(source.is_dir):
                if not recursive:
                    logger.info(f"omitting directory {source}")
                else:
                    cur_dest = dest / source.name
                    source_mode = (await _do_path_op(source.stat)).st_mode
                    if not await _do_path_op(cur_dest.exists):
                        await _do_path_op(cur_dest.mkdir, source_mode)
                    await self._cp_dir(source, cur_dest, force)
            else:  # source is a file
                cur_dest = dest
                if await _do_path_op(dest.exists) and await _do_path_op(dest.is_dir):
                    cur_dest = dest / source.name
                if not await _do_path_op(cur_dest.exists) or force:
                    await _do_path_op(cur_dest.write_bytes, await _do_path_op(source.read_bytes))

    async def is_file(self, path: str | PurePath) -> bool:
        """Return True if the entry is a file

        ```python
        p.fs.is_file("/tmp/demo/hello.txt")  # True
        p.fs.is_file("/tmp/demo")  # False
        ```
        """
        return ((await self.stat(path)).st_mode & S_IFMT) == S_IFREG

    async def _chown(self, path: str | PurePath, uid: int, gid: int) -> None:
        """Change owner and group for a remote path."""
        if (await self._client.symbols.chown(path, uid, gid)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to chown: {path}")

    async def chown(self, path: str | PurePath, uid: int, gid: int, recursive: bool = False) -> None:
        """Change owner and group for a path, optionally recursively.

        ```python
        p.fs.chown("/tmp/demo/sub", 0, 0, recursive=True)
        ```
        """
        if not recursive:
            await self._chown(path, uid, gid)
            return

        async for file in self.find(path, topdown=False):
            await self._chown(file, uid, gid)

    async def _chmod(self, path: str | PurePath, mode: int) -> None:
        """Change mode bits for a remote path."""
        if (await self._client.symbols.chmod(path, mode)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to chmod: {path}")

    async def chmod(self, path: str | PurePath, mode: int, recursive: bool = False) -> None:
        """Change mode bits for a path, optionally recursively.

        ```python
        p.fs.chmod("/tmp/demo/hello.txt", 0o644)
        p.fs.chmod("/tmp/demo/sub", 0o755, recursive=True)
        ```
        """
        if not recursive:
            await self._chmod(path, mode)
            return

        async for file in self.find(path, topdown=False):
            await self._chmod(file, mode)

    async def _remove(self, path: str | PurePath, force=False) -> None:
        """Remove a file on the remote filesystem."""
        if (await self._client.symbols.remove(path)).c_int32 < 0 and not force:
            await self._client.raise_errno_exception(f"failed to remove: {path}")

    async def remove(self, path: str | PurePath, recursive: bool = False, force: bool = False) -> None:
        """Remove a file or directory tree on the remote filesystem. Symbolic links are removed, never followed.

        ```python
        p.fs.remove("/tmp/demo/hello.txt")
        p.fs.remove("/tmp/demo/sub", recursive=True)
        p.fs.remove("/tmp/demo/missing", recursive=True, force=True)  # no error
        ```
        """
        if recursive:
            try:
                is_dir = ((await self.lstat(path)).st_mode & S_IFMT) == S_IFDIR
            except RpcFileNotFoundError:
                if force:
                    return
                raise
            if is_dir:
                # symlinks are removed, never followed
                for entry in await self.scandir(path):
                    await self.remove(entry.path, recursive=await entry.is_dir(follow_symlinks=False), force=force)
        await self._remove(path, force=force)

    async def rename(self, old: str | PurePath, new: str | PurePath) -> None:
        """Rename or move a path on the remote filesystem.

        ```python
        p.fs.rename("/tmp/demo/hello.txt", "/tmp/demo/sub/moved.txt")
        ```
        """
        if (await self._client.symbols.rename(old, new)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to rename: {old} -> {new}")

    async def _mkdir(self, path: str | PurePath, mode: int = 0o777) -> None:
        """Create a directory on the remote filesystem."""
        if (await self._client.symbols.mkdir(path, mode)).c_int64 < 0:
            await self._client.raise_errno_exception(f"failed to mkdir: {path}")

        # os may not always respect the permission given by the mode argument to mkdir
        await self.chmod(path, mode)

    async def mkdir(
        self,
        path: str | PurePath,
        mode: int = 0o777,
        parents: bool = False,
        exist_ok: bool = False,
    ) -> None:
        """Create a directory, optionally creating parent directories.

        ```python
        p.fs.mkdir("/tmp/demo/new")
        p.fs.mkdir("/tmp/demo/a/b/c", parents=True)
        p.fs.mkdir("/tmp/demo/sub", exist_ok=True)  # already there: no error
        ```
        """
        if not parents:
            try:
                await self._mkdir(path, mode=mode)
            except RpcFileExistsError:
                if not exist_ok:
                    raise
            return

        dir_path = PurePosixPath(await self.pwd())
        for part in PurePosixPath(path).parts:
            dir_path = dir_path / part
            with contextlib.suppress(RpcIsADirectoryError, RpcFileExistsError):
                await self._mkdir(dir_path, mode=mode)

    async def chdir(self, path: str | PurePath) -> None:
        """Change the remote process working directory.

        ```python
        p.fs.chdir("/usr")
        p.fs.pwd()  # '/usr'
        ```
        """
        if (await self._client.symbols.chdir(path)).c_int64 < 0:
            await self._client.raise_errno_exception(f"failed to chdir: {path}")

    async def readlink(self, path: str | PurePath, absolute: bool = True) -> str:
        """Read the symlink target on the remote filesystem.

        ```python
        p.fs.readlink("/tmp/demo/link")  # '/tmp/demo/hello.txt'
        p.fs.readlink("/tmp/demo/link", absolute=False)  # 'hello.txt'
        ```
        """
        async with self._client.safe_calloc(MAXPATHLEN) as buf:
            if (await self._client.symbols.readlink(path, buf, MAXPATHLEN)).c_int64 < 0:
                await self._client.raise_errno_exception(f"readlink failed for: {path}")
            if absolute:
                return str(Path(path).parent / await buf.peek_str())
            return await buf.peek_str()

    async def realpath(self, path: str | PurePath) -> str:
        """Resolve a path on the remote filesystem to an absolute path.

        ```python
        p.fs.realpath("/usr/lib/../bin")  # '/usr/bin'
        ```
        """
        async with self._client.safe_malloc(MAXPATHLEN) as buf:
            if await self._client.symbols.realpath(path, buf) == 0:
                await self._client.raise_errno_exception(f"realpath failed for: {path}")
            return await buf.peek_str()

    async def is_symlink(self, path: str | PurePath) -> bool:
        """Return True if the path is a symbolic link.

        ```python
        p.fs.is_symlink("/tmp/demo/link")  # True
        p.fs.is_symlink("/tmp/demo/hello.txt")  # False
        ```
        """
        try:
            await self.readlink(path)
        except BadReturnValueError:
            return False
        return True

    async def open(self, file: str | PurePath, mode: str, access: int = 0o777) -> File[ClientT_co]:
        """
        call open(file, mode, access) at remote and get a context manager
        file object

        ```python
        async with await p.fs.open("/tmp/demo/hello.txt", "r") as f:
            print(await f.read())  # b'hello world'
        ```

        :param file: filename to be opened
        :param mode: one of:
            'r' - read only
            'r+' - read and write. exception if file doesn't exist
            'rw' - read and write. create if it doesn't exist. also truncate.
            'w' - write only. create if it doesn't exist. also truncate.
            'w+' - read and write. create if it doesn't exist.
        :param access: access mode as octal value
        :return: a context manager file object
        """
        available_modes = {
            "r": O_RDONLY,
            "r+": O_RDWR,
            "rw": O_RDWR | O_CREAT | O_TRUNC,
            "w": O_WRONLY | O_CREAT | O_TRUNC,
            "w+": O_RDWR | O_CREAT,
        }
        mode_int = available_modes.get(mode)
        if mode_int is None:
            raise ArgumentError(f"mode can be only one of: {available_modes.keys()}")

        fd = (await self._client.symbols.open(file, mode_int, access, va_list_index=2)).c_int32
        if fd < 0:
            await self._client.raise_errno_exception(f"failed to open: {file}")

        return File(self._client, fd)

    async def write_file(self, file: str | PurePath, buf: bytes, access: int = 0o777) -> None:
        """Write `buf` to a remote file, creating or truncating it.

        ```python
        p.fs.write_file("/tmp/demo/new.txt", b"hello world")
        ```
        """
        async with await self.open(file, "w", access=access) as f:
            await f.write(buf)

    async def read_file(self, file: str | PurePath) -> bytes:
        """Return the content of a remote file.

        ```python
        p.fs.read_file("/tmp/demo/hello.txt")  # b'hello world'
        ```
        """
        async with await self.open(file, "r") as f:
            return await f.read()

    def remote_path(self, path: str | PurePath) -> RemotePath[ClientT_co]:
        """Return a pathlib-like `RemotePath` for a path on the remote.

        ```python
        path = p.fs.remote_path("/tmp/demo") / "hello.txt"
        path.read_text()  # 'hello world'
        ```
        """
        return RemotePath(path, client=self._client)

    async def pull(
        self,
        remotes: list[str | PurePath] | str | PurePath,
        local: str | PurePath,
        recursive: bool = False,
        force: bool = False,
    ):
        """pull complete directory tree

        ```python
        p.fs.pull("/tmp/demo/hello.txt", "hello.txt")
        p.fs.pull("/tmp/demo", "backup", recursive=True)  # creates ./backup/demo
        ```
        """
        if not isinstance(remotes, list):
            remotes = [posixpath.expanduser(remotes)]
        remotes_str = [posixpath.expanduser(remote) for remote in remotes]
        await self.cp([self.remote_path(remote) for remote in remotes_str], Path(str(local)), recursive, force)

    async def push(
        self,
        local_files: list[str | PurePath] | str | PurePath,
        remote: str | PurePath,
        recursive: bool = False,
        force: bool = False,
    ):
        """push complete directory tree

        ```python
        p.fs.push("hello.txt", "/tmp/demo/pushed.txt")
        p.fs.push("backup", "/tmp/demo", recursive=True)  # creates /tmp/demo/backup
        ```
        """
        if not isinstance(local_files, list):
            local_files = [posixpath.expanduser(local_files)]
        locals_str = [posixpath.expanduser(local) for local in local_files]
        await self.cp([Path(str(local)) for local in locals_str], self.remote_path(remote), recursive, force)

    async def touch(self, file: str | PurePath, mode: int = 0o666, exist_ok: bool = True) -> None:
        """simulate unix touch command for given file

        ```python
        p.fs.touch("/tmp/demo/empty.txt")
        p.fs.stat("/tmp/demo/empty.txt").st_size  # 0
        ```
        """
        if not exist_ok:
            try:
                await self.stat(file)
                raise RpcFileExistsError()
            except RpcFileNotFoundError:
                pass
        async with await self.open(file, "w+", mode):
            pass

    async def symlink(self, src: str | PurePath, dst: str | PurePath) -> int:
        """Create a symbolic link on the remote filesystem.

        ```python
        p.fs.symlink("hello.txt", "/tmp/demo/link2")  # /tmp/demo/link2 -> hello.txt
        ```
        """
        err = (await self._client.symbols.symlink(src, dst)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"symlink failed to create link: {dst}->{src}")
        return err

    async def link(self, src: str | PurePath, dst: str | PurePath) -> int:
        """Create a hard link on the remote filesystem.

        ```python
        p.fs.link("/tmp/demo/hello.txt", "/tmp/demo/hardlink")
        p.fs.stat("/tmp/demo/hello.txt").st_nlink  # 2
        ```
        """
        err = (await self._client.symbols.link(src, dst)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"link failed to create link: {dst}->{src}")
        return err

    async def pwd(self) -> str:
        """Return the remote working directory (getcwd() at remote).

        ```python
        p.fs.chdir("/usr")
        p.fs.pwd()  # '/usr'
        ```
        """
        chunk = await self._client.symbols.getcwd(0, 0)
        if chunk == 0:
            await self._client.raise_errno_exception("getcwd() failed")
        try:
            return await chunk.peek_str()
        finally:
            await self._client.symbols.free(chunk)

    async def listdir(self, path: str | PurePath = ".") -> list[str]:
        """get directory listing for a given dirname

        ```python
        sorted(p.fs.listdir("/tmp/demo"))  # ['hello.txt', 'link', 'sub']
        ```
        """
        return [e.name for e in await self.scandir(path)]

    async def scandir(self, path: str | PurePath = ".") -> list[DirEntry[ClientT_co]]:
        """get directory listing for a given dirname

        ```python
        for entry in p.fs.scandir("/tmp/demo"):
            print(entry.name, entry.is_dir())  # sub True
        ```
        """
        result = []
        for entry in (await self._client.listdir(path))[2:]:
            result.append(DirEntry(path, entry, self._client))
        return result

    @abc.abstractmethod
    async def stat(self, path: str | PurePath) -> Any:
        """Return stat info for a remote path (platform-specific implementation)."""

    @abc.abstractmethod
    async def lstat(self, path: str | PurePath) -> Any:
        """Return lstat info for a remote path (platform-specific implementation)."""

    @abc.abstractmethod
    async def fstat(self, fd: int) -> Any:
        """Return stat info for a remote file descriptor (platform-specific implementation)."""

    async def truncate(self, path: str | PurePath, length: int = 0) -> None:
        """Truncate or extend a remote file to `length` bytes.

        ```python
        p.fs.truncate("/tmp/demo/hello.txt", 5)
        p.fs.read_file("/tmp/demo/hello.txt")  # b'hello'
        ```
        """
        if (await self._client.symbols.truncate(path, length)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to truncate: {path}")

    async def utime(self, path: str | PurePath, atime: float, mtime: float) -> None:
        """Set the access and modification times (seconds since the epoch) of a remote path.

        ```python
        p.fs.utime("/tmp/demo/hello.txt", 1700000000, 1700000000)
        p.fs.stat("/tmp/demo/hello.txt").st_mtimespec.tv_sec  # 1700000000
        ```
        """
        # struct timeval[2]: a 64-bit tv_sec, then tv_usec padded to 64 bits
        times = struct.pack("<qqqq", int(atime), int(atime % 1 * 10**6), int(mtime), int(mtime % 1 * 10**6))
        if (await self._client.symbols.utimes(path, times)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to utimes: {path}")

    async def mkfifo(self, path: str | PurePath, mode: int = 0o666) -> None:
        """Create a named pipe on the remote filesystem.

        ```python
        p.fs.mkfifo("/tmp/demo/fifo")
        p.fs.stat("/tmp/demo/fifo").st_mode & S_IFMT == S_IFIFO  # True
        ```
        """
        if (await self._client.symbols.mkfifo(path, mode)).c_int32 < 0:
            await self._client.raise_errno_exception(f"failed to mkfifo: {path}")

    async def du(self, path: str | PurePath) -> int:
        """Return the disk space allocated to a remote path and everything under it, in bytes.

        ```python
        p.fs.du("/tmp/demo/hello.txt")  # 4096, one filesystem block
        p.fs.du("/tmp/demo")
        ```
        """
        # shortcut: a file hard-linked more than once under path is counted once per link
        st = await self.lstat(path)
        total = st.st_blocks * 512
        if (st.st_mode & S_IFMT) == S_IFDIR:
            total += await self._du_children(path)
        return total

    async def _du_children(self, path: str | PurePath) -> int:
        total = 0
        for entry in await self.scandir(path):
            total += (await entry.stat(follow_symlinks=False)).st_blocks * 512
            if await entry.is_dir(follow_symlinks=False):
                total += await self._du_children(entry.path)
        return total

    async def accessible(self, path: str | PurePath, mode: int = R_OK) -> bool:
        """check if a given path can be accessed.

        ```python
        p.fs.accessible("/tmp/demo/hello.txt")  # True
        p.fs.accessible("/tmp/demo/missing")  # False
        ```
        """
        err = await self._client.symbols.access(path, mode)
        return err == 0

    async def chflags(self, path: str | PurePath, flags: int = 0) -> None:
        """set file flags

        ```python
        p.fs.chflags("/tmp/demo/hello.txt", UF_HIDDEN)
        p.fs.chflags("/tmp/demo/hello.txt")  # clear the flags again
        ```
        """
        err = await self._client.symbols.chflags(path, flags)
        if err < 0:
            await self._client.raise_errno_exception(f"failed to chflags on: {path}")

    async def find(self, top: str | PurePath, topdown: bool = True) -> AsyncGenerator[str]:
        """traverse a file tree top to down

        ```python
        async for path in p.fs.find("/tmp/demo/sub"):
            print(path)  # /tmp/demo/sub, then /tmp/demo/sub/inner.txt
        ```
        """
        top = str(top)
        if topdown:
            if await self.accessible(top):
                yield top
            else:
                raise RpcFileNotFoundError(f"cannot access: {top}")

        async for root, dirs, files in self.walk(top, topdown=topdown):
            for name in files:
                yield os.path.join(root, name)
            for name in dirs:
                yield os.path.join(root, name)

        if not topdown:
            if await self.accessible(top):
                yield top
            else:
                raise RpcFileNotFoundError(f"cannot access: {top}")

    async def walk(
        self,
        top: str | PurePath,
        topdown: bool = True,
        onerror: Callable[[Exception], object] | None = None,
    ) -> AsyncGenerator[tuple[str, list[str], list[str]]]:
        """provides the same results as os.walk(top): a symlink to a directory is listed, and not descended into

        ```python
        async for root, dirs, files in p.fs.walk("/tmp/demo/sub"):
            print(root, dirs, files)  # /tmp/demo/sub [] ['inner.txt']
        ```
        """
        top = str(top)
        dirs = []
        files = []
        links = set()
        try:
            for entry in await self.scandir(top):
                try:
                    if await entry.is_dir():
                        dirs.append(entry.name)
                        if await entry.is_symlink():
                            links.add(entry.name)
                    else:
                        files.append(entry.name)
                except Exception as e:
                    if not onerror:
                        raise
                    onerror(e)
        except Exception as e:
            if not onerror:
                raise
            onerror(e)

        if topdown:
            yield top, dirs, files

        for d in dirs:
            if d in links:
                continue
            async for item in self.walk(posixpath.join(top, d), topdown=topdown, onerror=onerror):
                yield item

        if not topdown:
            yield top, dirs, files

    @asynccontextmanager
    async def remote_file(self, remote: str | PurePath) -> AsyncGenerator[Path]:
        """Edit a remote file locally: yields a local copy (a `pathlib.Path`) and pushes it back on exit.

        ```python
        async with p.fs.remote_file("/tmp/demo/hello.txt") as local:
            local.write_text(local.read_text().upper())  # the remote file becomes "HELLO WORLD"
        ```
        """
        with tempfile.TemporaryDirectory() as local_dir:
            local = Path(local_dir) / PurePosixPath(remote).name
            if await self.accessible(remote):
                await self.pull(remote, local.absolute())
            try:
                yield local.absolute()
            finally:
                await self.push(local, remote, force=True)

    async def remote_temp_dir(
        self, directory: str | PurePath = "/tmp", mode: int = 0o700
    ) -> RemoteTemporaryDir[ClientT_co]:
        """Generate a random temp directory name and create it in the given directory (default '/tmp').

        ```python
        async with await p.fs.remote_temp_dir("/tmp/demo") as temp_dir:
            await (temp_dir / "scratch.bin").write_bytes(bytes(16))  # removed with the directory on exit
        ```

        :param directory: Directory to create the temp directory inside (default '/tmp').
        :param mode: Mode to create the temp directory with (default 0o700).
        """
        remote_dir = self.remote_path(directory)
        if not await remote_dir.exists():
            raise RpcFileNotFoundError(f"remote dir {remote_dir} does not exist")

        while True:
            temp_dir = remote_dir / ("tmpdir_" + "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789_", k=8)))
            try:
                await temp_dir.mkdir(mode=mode)
            except RpcFileExistsError:
                continue
            break

        return RemoteTemporaryDir(temp_dir, client=self._client)
