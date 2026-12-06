import os
import tempfile
from pathlib import Path
from stat import S_IMODE, S_ISFIFO

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.consts import UF_IMMUTABLE
from rpcclient.core.structs.consts import LOCK_EX, LOCK_NB, LOCK_UN
from rpcclient.core.subsystems.fs import RemotePath
from rpcclient.exceptions import BadReturnValueError, RpcFileExistsError, RpcFileNotFoundError, RpcPermissionError
from tests._types import SyncClient


async def test_touch(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    await client.fs.touch(file, mode=0o666)
    umask = await client.symbols.umask(0o22)
    await client.symbols.umask(umask)
    assert S_IMODE((await client.fs.stat(file)).st_mode) == 0o666 & ~umask


async def test_chown(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    await client.fs.touch(file)
    pre_chown_stat = await client.fs.stat(file)
    await client.fs.chown(file, 2, -1)
    post_chown_stat = await client.fs.stat(file)
    assert post_chown_stat.st_uid == 2
    assert pre_chown_stat.st_gid == post_chown_stat.st_gid


async def test_chmod(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    await client.fs.touch(file, mode=0o777)
    await client.fs.chmod(file, 0o666)
    assert S_IMODE((await client.fs.stat(file)).st_mode) == 0o666


async def test_open(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    async with await client.fs.open(file, "rw", 0o666):
        pass
    umask = await client.symbols.umask(0o22)
    await client.symbols.umask(umask)
    assert S_IMODE((await client.fs.stat(file)).st_mode) == 0o666 & ~umask


async def test_file_write_returns_length(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    data = b"hello world"
    async with await client.fs.open(tmp_path / "write.txt", "w") as f:
        assert await f.write(data) == len(data)
    assert await client.fs.read_file(tmp_path / "write.txt") == data


async def test_flock(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "lock.txt"
    async with await client.fs.open(file, "w+") as f:
        await f.flock(LOCK_EX | LOCK_NB)
        await f.flock(LOCK_UN)


async def test_remove(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    await client.fs.touch(file)
    await client.fs.remove(file)
    assert not await client.fs.accessible(file)


async def test_remove_recursive_force_missing(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.remove(tmp_path / "missing", recursive=True, force=True)
    with pytest.raises(RpcFileNotFoundError):
        await client.fs.remove(tmp_path / "missing", recursive=True)


async def test_remove_recursive_symlinks(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.mkdir(tmp_path / "outside")
    await client.fs.touch(tmp_path / "outside" / "keep")
    await client.fs.mkdir(tmp_path / "tree" / "sub", parents=True)
    await client.fs.touch(tmp_path / "tree" / "sub" / "file")
    await client.fs.symlink("nowhere", tmp_path / "tree" / "dangling")
    await client.fs.symlink("../outside", tmp_path / "tree" / "dirlink")

    await client.fs.remove(tmp_path / "tree", recursive=True)

    # the links are removed, not followed
    assert await client.fs.listdir(tmp_path) == ["outside"]
    assert await client.fs.listdir(tmp_path / "outside") == ["keep"]


async def test_walk_dangling_symlink(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.symlink("nowhere", tmp_path / "dangling")
    assert [entry async for entry in client.fs.walk(tmp_path)] == [(f"{tmp_path}", [], ["dangling"])]


async def test_is_dir_is_file_unix_socket(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    path = tmp_path / "sock"
    async with await client.network.unix_listen(str(path)):
        assert not await path.is_dir()
        assert not await path.is_file()
        assert not await client.fs.is_file(path)
    assert await tmp_path.is_dir()
    assert not await tmp_path.is_file()


async def test_mkdir(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    dir_ = tmp_path / "test_dir"
    await client.fs.mkdir(dir_, 0o666)
    assert await client.fs.accessible(dir_)


async def test_chdir_pwd(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.chdir(tmp_path)
    assert await client.fs.pwd() == str(tmp_path)


async def test_symlink(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    symlink = tmp_path / "temp1.txt"
    await client.fs.touch(file)
    await client.fs.symlink(file, symlink)
    assert await client.fs.accessible(symlink)
    assert await client.fs.readlink(symlink) == str(file)


async def test_realpath(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    assert await client.fs.realpath(tmp_path / "././") == str(tmp_path)


async def test_link(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.write_file(tmp_path / "temp.txt", b"hello")
    await client.fs.link((tmp_path / "temp.txt"), (tmp_path / "temp1.txt"))
    assert await client.fs.read_file(tmp_path / "temp1.txt") == b"hello"


async def test_listdir(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    assert not await client.fs.listdir(tmp_path)
    await client.fs.touch(tmp_path / "temp.txt")
    assert await client.fs.listdir(tmp_path) == ["temp.txt"]


async def test_listdir_non_exists(client):
    with pytest.raises(RpcFileNotFoundError):
        await client.fs.listdir("/non_exists_path")


async def test_push_expand_path(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        local_file = Path(temp_dir) / "local"
        local_file.touch()
        remote_file = tmp_path / "temp.txt"
        await client.fs.push(local_file, remote_file)
        assert await remote_file.exists()


async def test_pull_expand_path(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        remote_file = tmp_path / "temp.txt"
        await remote_file.touch()
        local_file = Path(temp_dir) / "local"
        await client.fs.pull(remote_file, local_file)
        assert local_file.exists()


@pytest.mark.parametrize("file_size", [1024, 10240, 102400])
async def test_push_pull_with_different_sizes(client, tmp_path, file_size):
    assert not await client.fs.listdir(tmp_path)
    local = Path("/tmp/temp.bin")
    local_pull = Path("/tmp/temp2.bin")
    remote = tmp_path / "temp.bin"

    with open(local, "wb") as f:
        f.write(b"\0" * file_size)

    await client.fs.push(local, remote)

    assert (await client.fs.lstat(remote)).st_size == file_size
    await client.fs.pull(remote, local_pull)
    assert local_pull.stat().st_size == file_size
    local.unlink(missing_ok=True)
    local_pull.unlink(missing_ok=True)


async def test_pull(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.touch(tmp_path / "a")
    with tempfile.TemporaryDirectory() as local_dir:
        local_dir = Path(local_dir)
        await client.fs.pull(tmp_path / "a", local_dir)
        assert (local_dir / "a").exists()
    with tempfile.TemporaryDirectory() as local_dir:
        local_dir = Path(local_dir)
        await client.fs.pull(tmp_path / "a", local_dir / "a")
        assert (local_dir / "a").exists()

    await client.fs.mkdir(tmp_path / "b")
    with tempfile.TemporaryDirectory() as local_dir:
        local_dir = Path(local_dir)
        await client.fs.pull(tmp_path / "b", local_dir, recursive=True)
        assert (local_dir / "b").exists()
        await client.fs.pull(tmp_path / "b", local_dir / "b", recursive=True)
        assert (local_dir / "b" / "b").exists()


async def test_push_pull_dir(client: SyncClient, tmp_path: RemotePath[SyncClient]):
    await (tmp_path / "a").touch()
    with tempfile.TemporaryDirectory() as local_dir:
        local_dir = Path(local_dir)
        await client.fs.pull(tmp_path, local_dir, recursive=True)
        assert (local_dir / tmp_path.name / "a").exists()
    with tempfile.TemporaryDirectory() as local_dir:
        local_dir = Path(local_dir)
        (local_dir / "b").touch()
        await client.fs.push(local_dir, tmp_path, recursive=True)
        a = tmp_path / local_dir.name / "b"
        assert await a.exists()


async def test_push_pull_dir_symlinks(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    source = tmp_path / "source"
    await source.mkdir()
    await client.fs.write_file(source / "hello.txt", b"hello")
    await client.fs.symlink("hello.txt", source / "link")
    with tempfile.TemporaryDirectory() as local_dir:
        local = Path(local_dir) / "source"
        # the second and third pulls find the link already there
        for force in (False, True, False):
            await client.fs.pull(source, local_dir, recursive=True, force=force)
            assert os.readlink(local / "link") == "hello.txt"
        for force in (False, True, False):
            await client.fs.push(local, tmp_path / "pushed", recursive=True, force=force)
            assert await client.fs.readlink(tmp_path / "pushed" / "source" / "link", absolute=False) == "hello.txt"


async def test_scandir_sanity(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    entries = list(await client.fs.scandir(tmp_path))
    assert not entries
    await client.fs.write_file(tmp_path / "temp.txt", b"hello")
    entries = list(await client.fs.scandir(tmp_path))
    assert len(entries) == 1
    assert entries[0].name == "temp.txt"
    assert entries[0].path == str(tmp_path / "temp.txt")
    assert await entries[0].is_file()
    assert not await entries[0].is_dir()
    assert not await entries[0].is_symlink()
    assert entries[0].inode() == (await entries[0].stat()).st_ino


async def test_stat_sanity(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "temp.txt"
    await client.fs.write_file(file, b"h" * 0x10000)
    client_stat = await client.fs.stat(file)
    path_stat = await client.fs.stat(file)
    assert path_stat.st_dev == client_stat.st_dev
    assert path_stat.st_ino == client_stat.st_ino
    assert path_stat.st_mode == client_stat.st_mode
    assert path_stat.st_nlink == client_stat.st_nlink
    assert path_stat.st_uid == client_stat.st_uid
    assert path_stat.st_gid == client_stat.st_gid
    assert path_stat.st_rdev == client_stat.st_rdev
    assert path_stat.st_atime == client_stat.st_atime
    assert path_stat.st_mtime == client_stat.st_mtime
    assert path_stat.st_ctime == client_stat.st_ctime
    assert path_stat.st_size == client_stat.st_size
    assert path_stat.st_blocks == client_stat.st_blocks
    assert path_stat.st_blksize == client_stat.st_blksize
    assert path_stat.st_flags == client_stat.st_flags
    assert path_stat.st_gen == client_stat.st_gen


async def test_walk(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.mkdir(tmp_path / "dir_a")
    await client.fs.touch(tmp_path / "dir_a" / "a1.txt")
    await client.fs.touch(tmp_path / "dir_a" / "a2.txt")
    await client.fs.mkdir(tmp_path / "dir_b")
    await client.fs.touch(tmp_path / "dir_b" / "b1.txt")
    await client.fs.touch(tmp_path / "dir_b" / "b2.txt")

    assert [entry async for entry in client.fs.walk(tmp_path)] == [
        (f"{tmp_path}", ["dir_b", "dir_a"], []),
        (f"{tmp_path}/dir_b", [], ["b2.txt", "b1.txt"]),
        (f"{tmp_path}/dir_a", [], ["a1.txt", "a2.txt"]),
    ]


@pytest.mark.darwin
async def test_xattr(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    await client.fs.setxattr(tmp_path, "KEY", b"VALUE")
    assert await client.fs.getxattr(tmp_path, "KEY") == b"VALUE"
    assert await client.fs.listxattr(tmp_path) == ["KEY"]
    assert await client.fs.dictxattr(tmp_path) == {"KEY": b"VALUE"}
    await client.fs.removexattr(tmp_path, "KEY")
    assert await client.fs.listxattr(tmp_path) == []


@pytest.mark.darwin
async def test_chflags(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    # create temporary file
    file = tmp_path / "file"
    async with await client.fs.open(file, "w"):
        pass
    # make it immutable
    await client.fs.chflags(file, UF_IMMUTABLE)
    # verify we cannot remove it
    with pytest.raises(RpcPermissionError):
        await client.fs.remove(file)
    # restore its permissions
    await client.fs.chflags(file, 0)
    # verify removal succeeds
    await client.fs.remove(file)


async def test_file_stat_and_truncate(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "file"
    await file.write_bytes(b"0123456789")
    async with await file.open("r") as f:
        assert (await f.stat()).st_ino == (await file.stat()).st_ino
        assert (await f.stat()).st_size == 10
    await client.fs.truncate(file, 5)
    assert await file.read_bytes() == b"01234"
    async with await client.fs.open(file, "rw") as f:
        await f.write(b"abcdef")
        await f.truncate(3)
    assert await file.read_bytes() == b"abc"


async def test_utime(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "file"
    await file.touch()
    await client.fs.utime(file, 1000000000.5, 1200000000.25)
    st = await file.stat()
    assert (st.st_atime, st.st_mtime) == (1000000000.5, 1200000000.25)


async def test_mkfifo(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    await client.fs.mkfifo(tmp_path / "fifo")
    assert S_ISFIFO((await client.fs.stat(tmp_path / "fifo")).st_mode)


async def test_du(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    empty = await client.fs.du(tmp_path)
    await client.fs.mkdir(tmp_path / "sub")
    await client.fs.write_file(tmp_path / "sub" / "file", b"x" * 0x100000)
    assert await client.fs.du(tmp_path) - empty >= 0x100000
    assert await client.fs.du(tmp_path / "sub" / "file") >= 0x100000


async def test_remote_path_operations(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    file = tmp_path / "file"
    assert await file.write_text("héllo") == 6
    assert await file.read_text() == "héllo"
    assert await file.is_file()
    assert not await file.is_symlink()
    renamed = await file.rename(tmp_path / "renamed")
    assert not await file.exists()
    await renamed.unlink()
    assert not await renamed.exists()
    await (tmp_path / "dir").mkdir()
    await (tmp_path / "dir").rmdir()
    assert not await (tmp_path / "dir").exists()


@pytest.mark.darwin
async def test_mounts(client: DarwinClient) -> None:
    assert "/" in [mount.f_mntonname for mount in await client.fs.mounts()]


@pytest.mark.darwin
async def test_clonefile_and_copyfile(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    await client.fs.write_file(tmp_path / "file", b"data")
    await client.fs.clonefile(tmp_path / "file", tmp_path / "clone")
    await client.fs.copyfile(tmp_path / "file", tmp_path / "copy")
    assert await client.fs.read_file(tmp_path / "clone") == b"data"
    assert await client.fs.read_file(tmp_path / "copy") == b"data"
    with pytest.raises(RpcFileExistsError):
        await client.fs.clonefile(tmp_path / "file", tmp_path / "clone")


@pytest.mark.ios
async def test_protection_class(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    await client.fs.write_file(tmp_path / "file", b"data")
    await client.fs.set_protection_class(tmp_path / "file", 2)
    assert await client.fs.get_protection_class(tmp_path / "file") == 2


@pytest.mark.darwin
async def test_entitlements(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    assert await client.fs.entitlements("/usr/libexec/trustd")
    assert await client.fs.entitlements("/bin/ls") == {}
    with pytest.raises(BadReturnValueError):
        await client.fs.entitlements(tmp_path / "missing")


@pytest.mark.darwin
async def test_statfs(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    vfs = await client.fs.statfs(tmp_path)
    assert vfs.f_blocks > 0
    assert vfs.f_mntonname.startswith("/")
    assert vfs.f_mntfromname


async def test_walk_does_not_descend_into_symlinked_directories(
    client: SyncClient, tmp_path: RemotePath[SyncClient]
) -> None:
    await client.fs.mkdir(tmp_path / "outside")
    await client.fs.write_file(tmp_path / "outside" / "keep", b"")
    await client.fs.mkdir(tmp_path / "tree")
    await client.fs.symlink(tmp_path / "outside", tmp_path / "tree" / "link")
    walked = [item async for item in client.fs.walk(tmp_path / "tree")]
    assert walked == [(str(tmp_path / "tree"), ["link"], [])]
    # so a recursive chmod stays inside the tree
    before = (await client.fs.stat(tmp_path / "outside" / "keep")).st_mode
    await client.fs.chmod(tmp_path / "tree", 0o700, recursive=True)
    assert (await client.fs.stat(tmp_path / "outside" / "keep")).st_mode == before


async def test_remote_path_remove_dangling_symlink(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    link = tmp_path / "dangling"
    await client.fs.symlink(tmp_path / "missing", link)
    await link.remove()
    assert not await client.fs.listdir(tmp_path)
    await link.remove()  # a missing path is not an error


async def test_remote_path_derived_paths_stay_bound(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    path = tmp_path / "dir" / "file.txt"
    await path.parent.mkdir()
    await path.write_bytes(b"data")
    derived = {
        "parent": path.parent,
        "parents[0]": path.parents[0],
        "parents[-1]": path.parents[len(path.parents) - 1],
        "with_name": path.with_name("other.txt"),
        "with_suffix": path.with_suffix(".bin"),
        "with_stem": path.with_stem("renamed"),
        "relative_to": path.relative_to(tmp_path),
        "joinpath": tmp_path.joinpath("dir", "file.txt"),
    }
    assert str(derived["parent"]) == f"{tmp_path}/dir"
    assert str(derived["parents[-1]"]) == "/"
    assert str(derived["with_name"]) == f"{tmp_path}/dir/other.txt"
    assert str(derived["with_suffix"]) == f"{tmp_path}/dir/file.bin"
    assert str(derived["with_stem"]) == f"{tmp_path}/dir/renamed.txt"
    assert str(derived["relative_to"]) == "dir/file.txt"
    for name, value in derived.items():
        assert isinstance(value, RemotePath), name
        # every one of them can talk to the target
        assert isinstance(await value.exists(), bool), name
    assert await derived["parent"].is_dir()
    assert await derived["joinpath"].read_bytes() == b"data"
