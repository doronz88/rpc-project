import socket
import struct

import pytest

from rpcclient.clients.darwin import structs
from rpcclient.clients.darwin.structs import (
    LOAD_COMMAND_TYPE,
    arm_thread_state64_t,
    build_version_command_t,
    encryption_info_command_64,
    fat_arch,
    in4in6_addr,
    in_sockinfo,
    mach_header_t,
    parse_fat_header,
    parse_mach_header,
    parse_procargs2,
    parse_socket_fdinfo,
    pbi_flags_t,
    proc_bsdinfo,
    so_family_t,
    so_kind_t,
    socket_fdinfo,
    stat64,
    tcp_sockinfo,
    timespec,
    timeval,
    un_sockinfo,
    version_t,
)
from rpcclient.clients.linux import structs as linux_structs
from rpcclient.core.structs import generic
from rpcclient.core.structs.consts import AF_INET, AF_INET6, AF_UNIX
from rpcclient.core.structs.generic import sockaddr, sockaddr_in, sockaddr_in6, sockaddr_un, st_flags_t


# sizeof() of each struct, as clang reports it for the macOS SDK headers (arm64 and x86_64 agree)
DARWIN_SIZES = {
    "stat64": 144,
    "statfs64": 2168,
    "timeval": 16,
    "timespec": 16,
    "utsname": 1280,
    "proc_bsdinfo": 136,
    "proc_taskinfo": 96,
    "proc_taskallinfo": 232,
    "proc_regioninfo": 96,
    "proc_fdinfo": 8,
    "proc_fileinfo": 24,
    "vinfo_stat": 136,
    "vnode_info": 152,
    "vnode_info_path": 1176,
    "vnode_fdinfowithpath": 1200,
    "proc_vnodepathinfo": 2352,
    "rusage_info_v4": 296,
    "in_sockinfo": 80,
    "tcp_sockinfo": 120,
    "un_sockinfo": 528,
    "pipe_info": 160,
    "pipe_fdinfo": 184,
    "pshm_info": 1168,
    "pshm_fdinfo": 1192,
    "sockbuf_info": 24,
    "ndrv_info": 24,
    "kern_event_info": 12,
    "kern_ctl_info": 120,
    "task_dyld_info": 20,
    "task_vm_info": 372,
    "pollfd": 8,
    "mach_header_t": 32,
    "fat_arch": 20,
    "thread_identifier_info": 24,
    "ipc_info_name_t": 28,
    "vm_region_basic_info_64": 36,
    "dyld_image_info_t": 24,
    "arm_thread_state64_t": 272,
    "x86_thread_state64_t": 168,
    "memorystatus_priority_entry_t": 24,
    # up to the protocol union, which parse_socket_fdinfo() reads by soi_kind
    "socket_info": 240,
    "socket_fdinfo": 264,
}
GENERIC_SIZES = {
    "sockaddr_in": 16,
    "sockaddr_in6": 28,
    "sockaddr_un": 106,
    "hostent": 32,
    "ifaddrs": 56,
    "_dl_info": 32,
    "block_literal": 32,
    "block_descriptor": 16,
}


@pytest.mark.parametrize(("name", "size"), DARWIN_SIZES.items())
def test_darwin_struct_sizes(name: str, size: int) -> None:
    assert size == getattr(structs, name).SIZE


@pytest.mark.parametrize(("name", "size"), GENERIC_SIZES.items())
def test_generic_struct_sizes(name: str, size: int) -> None:
    assert size == getattr(generic, name).SIZE


def test_linux_struct_sizes() -> None:
    assert linux_structs.utsname.SIZE == 6 * 65
    assert linux_structs.dirent.SIZE == 19 + 256
    entry = linux_structs.dirent.parse(struct.pack("<I4xQHB", 7, 1, 24, 4) + b"name".ljust(256, b"\x00"))
    assert (entry.d_ino, entry.d_off, entry.d_reclen, entry.d_type, entry.d_name) == (7, 1, 24, 4, "name")


def test_timeval_round_trip() -> None:
    data = timeval(tv_sec=5, tv_usec=7).build()
    assert data == struct.pack("<I4xI4x", 5, 7)
    assert timeval.parse(data) == timeval(tv_sec=5, tv_usec=7)


def test_sockaddr_build() -> None:
    assert sockaddr_in(sin_addr=socket.inet_aton("1.2.3.4"), sin_port=0x1234).build() == (
        struct.pack("<h", AF_INET) + b"\x12\x34" + bytes([1, 2, 3, 4]) + bytes(8)
    )
    address = socket.inet_pton(socket.AF_INET6, "::1")
    assert sockaddr_in6(sin6_addr=address, sin6_port=80).build() == (
        struct.pack("<h", AF_INET6) + b"\x00\x50" + bytes(4) + address + bytes(4)
    )
    unix = sockaddr_un(sun_path="/tmp/sock").build()
    assert unix == bytes([0, AF_UNIX]) + b"/tmp/sock".ljust(104, b"\x00")
    assert sockaddr_un.parse(unix).sun_path == "/tmp/sock"
    assert sockaddr.parse(bytes([16, AF_INET])).sa_family == AF_INET


def test_stat64_nested_records_and_flags() -> None:
    data = bytearray(stat64.SIZE)
    struct.pack_into("<IHHQIII", data, 0, 1, 0o100644, 2, 99, 501, 20, 0)  # st_dev .. st_rdev
    struct.pack_into("<qq", data, 32, 100, 500_000_000)  # st_atimespec
    struct.pack_into("<qq", data, 80, 7, 0)  # st_birthtimespec
    struct.pack_into("<qqiIIi", data, 96, 1234, 8, 4096, 2 | 0x20000, 5, -1)  # st_size .. st_lspare
    parsed = stat64.parse(bytes(data))
    assert (parsed.st_dev, parsed.st_mode, parsed.st_nlink, parsed.st_ino) == (1, 0o100644, 2, 99)
    assert (parsed.st_uid, parsed.st_gid) == (501, 20)
    assert parsed.st_atimespec == timespec(tv_sec=100, tv_nsec=500_000_000)
    assert parsed.st_atime == 100.5
    assert parsed.st_btime == 7
    assert (parsed.st_size, parsed.st_blocks, parsed.st_blksize) == (1234, 8, 4096)
    assert parsed.st_flags == st_flags_t.UF_IMMUTABLE | st_flags_t.SF_IMMUTABLE
    assert st_flags_t.UF_IMMUTABLE in parsed.st_flags
    assert (parsed.st_gen, parsed.st_lspare) == (5, -1)
    assert parsed.build() == bytes(data)


def test_proc_bsdinfo_strings_and_flags() -> None:
    data = bytearray(proc_bsdinfo.SIZE)
    struct.pack_into("<I", data, 0, pbi_flags_t.PROC_FLAG_LP64 | pbi_flags_t.PROC_FLAG_CTTY)
    data[48:52] = b"comm"
    data[64:68] = b"name"
    # the kernel can cut a name in the middle of a UTF-8 character
    data[68:70] = "é".encode()[:1] + b"\x00"
    parsed = proc_bsdinfo.parse(bytes(data))
    assert pbi_flags_t.PROC_FLAG_LP64 in parsed.pbi_flags
    assert pbi_flags_t.PROC_FLAG_SYSTEM not in parsed.pbi_flags
    assert parsed.pbi_comm == "comm"
    assert parsed.pbi_name == "name�"


def test_arm_thread_state_round_trip() -> None:
    state = arm_thread_state64_t.parse(struct.pack("<33QI4x", *range(33), 0x1000))
    assert state.x == list(range(29))
    assert (state.fp, state.lr, state.sp, state.pc, state.cpsr) == (29, 30, 31, 32, 0x1000)
    state.pc = 0x4141
    assert arm_thread_state64_t.parse(state.build()).pc == 0x4141


def test_build_version() -> None:
    data = struct.pack("<IIII", 1, 14 << 16 | 5 << 8 | 1, 15 << 16, 0)
    parsed = build_version_command_t.parse(data)
    assert parsed.minos == version_t(14, 5, 1)
    assert parsed.sdk == version_t(15, 0, 0)
    assert parsed.build() == data


def test_parse_procargs2() -> None:
    data = struct.pack("<I", 2) + b"/bin/ls\x00" + b"ls\x00-l\x00" + b"A=1\x00\x00\x00B=2\x00" + b"\x00" * 5
    parsed = parse_procargs2(data)
    assert parsed.argc == 2
    assert parsed.executable == "/bin/ls"
    assert parsed.argv == ["ls", "-l"]
    assert parsed.environ_apple == ["A=1", "B=2"]


@pytest.mark.parametrize(
    "padded_path",
    [
        b"/sbin/launchd\x00\x00\x00",  # as the kernel lays launchd out
        b"/bin/sleep\x00\x00\x00\x00\x00\x00",  # /bin/sleep: six NULs, which is not a multiple of 4 from argc
        b"/a\x00",
    ],
)
def test_parse_procargs2_skips_the_padding_after_the_executable(padded_path: bytes) -> None:
    # the path is padded to the pointer size, counted from the start of the kernel's string area
    parsed = parse_procargs2(struct.pack("<I", 2) + padded_path + b"sleep\x001000\x00A=1\x00")
    assert parsed.executable == padded_path.rstrip(b"\x00").decode()
    assert (parsed.argv, parsed.environ_apple) == (["sleep", "1000"], ["A=1"])


def _load_command(command: int, body: bytes) -> bytes:
    return struct.pack("<II", command, 8 + len(body)) + body


def test_parse_mach_header() -> None:
    commands = (
        _load_command(LOAD_COMMAND_TYPE.LC_UUID, bytes(range(16)))
        + _load_command(0x7FFF, b"unknown!")
        + _load_command(LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO_64, struct.pack("<IIII", 0x4000, 0x8000, 1, 0))
    )
    header = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 2, 2, 3, len(commands), 0, 0)
    parsed = parse_mach_header(header + commands)
    assert (parsed.magic, parsed.cputype, parsed.cpusubtype, parsed.ncmds) == (0xFEEDFACF, 0x0100000C, 2, 3)
    uuid, unknown, encryption = parsed.load_commands
    assert uuid.cmd is LOAD_COMMAND_TYPE.LC_UUID
    assert uuid.data.uuid == list(range(16))
    assert (unknown.cmd, unknown.data) == (0x7FFF, b"unknown!")
    assert encryption.cmd is LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO_64
    assert encryption.data == encryption_info_command_64(cryptoff=0x4000, cryptsize=0x8000, cryptid=1, _pad=0)
    # cryptid sits 8 bytes into the command's data
    cryptid_offset = encryption.data_offset + 8
    assert (header + commands)[cryptid_offset : cryptid_offset + 4] == struct.pack("<I", 1)
    assert mach_header_t.parse(header).sizeofcmds == len(commands)


def test_parse_fat_header() -> None:
    data = struct.pack(">II", 0xCAFEBABE, 2) + struct.pack(">5I", 7, 3, 0x4000, 100, 14)
    data += struct.pack(">5I", 0x0100000C, 0, 0x8000, 200, 14)
    parsed = parse_fat_header(data)
    assert (parsed.magic, parsed.nfat_arch) == (0xCAFEBABE, 2)
    assert parsed.archs == [
        fat_arch(cputype=7, cpusubtype=3, offset=0x4000, size=100, align=14),
        fat_arch(cputype=0x0100000C, cpusubtype=0, offset=0x8000, size=200, align=14),
    ]


def _socket_fdinfo(family: int, kind: int, protocol: bytes) -> bytes:
    data = bytearray(socket_fdinfo.SIZE)
    struct.pack_into("<I", data, 24 + 160, family)  # psi.soi_family
    struct.pack_into("<I", data, 24 + 232, kind)  # psi.soi_kind
    return bytes(data) + protocol


def _in_sockinfo(local: tuple[str, int], remote: tuple[str, int]) -> bytes:
    data = bytearray(in_sockinfo.SIZE)
    struct.pack_into(">H2xH", data, 0, remote[1], local[1])
    data[32 + 12 : 32 + 16] = socket.inet_aton(remote[0])
    data[48 + 12 : 48 + 16] = socket.inet_aton(local[0])
    return bytes(data)


def test_parse_socket_fdinfo_tcp() -> None:
    tcp = _in_sockinfo(("127.0.0.1", 5910), ("10.0.0.2", 443)) + struct.pack(
        "<i4iiIIQ", 4, 1, 2, 3, 4, 1460, 0, 0, 0xABC
    )
    parsed = parse_socket_fdinfo(_socket_fdinfo(AF_INET, so_kind_t.SOCKINFO_TCP, tcp))
    assert parsed.psi.soi_family is so_family_t.AF_INET
    assert parsed.psi.soi_kind is so_kind_t.SOCKINFO_TCP
    assert isinstance(parsed.psi.soi_proto, tcp_sockinfo)
    assert parsed.psi.soi_proto.tcpsi_ini.insi_lport == 5910
    assert parsed.psi.soi_proto.tcpsi_ini.insi_fport == 443
    assert parsed.psi.soi_proto.tcpsi_ini.insi_laddr.ina_46.i46a_addr4 == "127.0.0.1"
    assert parsed.psi.soi_proto.tcpsi_ini.insi_faddr.ina_46.i46a_addr4 == "10.0.0.2"
    assert (parsed.psi.soi_proto.tcpsi_state, parsed.psi.soi_proto.tcpsi_timer) == (4, [1, 2, 3, 4])
    assert (parsed.psi.soi_proto.tcpsi_mss, parsed.psi.soi_proto.tcpsi_tp) == (1460, 0xABC)


def test_parse_socket_fdinfo_udp_ipv6_address() -> None:
    data = bytearray(_in_sockinfo(("0.0.0.0", 53), ("0.0.0.0", 0)))
    data[48:64] = socket.inet_pton(socket.AF_INET6, "fe80::1")
    parsed = parse_socket_fdinfo(_socket_fdinfo(AF_INET6, so_kind_t.SOCKINFO_IN, bytes(data)))
    assert parsed.psi.soi_family is so_family_t.AF_INET6
    assert isinstance(parsed.psi.soi_proto, in_sockinfo)
    assert parsed.psi.soi_proto.insi_laddr.ina_6 == "fe80::1"


def test_parse_socket_fdinfo_unix() -> None:
    unix = bytearray(un_sockinfo.SIZE)
    unix[16:18] = bytes([106, AF_UNIX])
    unix[18 : 18 + 9] = b"/tmp/sock"
    parsed = parse_socket_fdinfo(_socket_fdinfo(AF_UNIX, so_kind_t.SOCKINFO_UN, bytes(unix)))
    assert isinstance(parsed.psi.soi_proto, un_sockinfo)
    assert parsed.psi.soi_proto.unsi_addr.ua_sun.sun_path == "/tmp/sock"
    assert parsed.psi.soi_proto.unsi_caddr.ua_sun.sun_path == ""
    # AF_UNIX isn't a so_family_t member, and still parses
    assert parsed.psi.soi_family == AF_UNIX


def test_parse_socket_fdinfo_generic_has_no_protocol_part() -> None:
    assert parse_socket_fdinfo(_socket_fdinfo(AF_INET, so_kind_t.SOCKINFO_GENERIC, b"")).psi.soi_proto is None


def test_in4in6_addr_round_trip() -> None:
    address = in4in6_addr(i46a_pad32=[0, 0, 0], i46a_addr4="192.168.1.7")
    assert address.build() == bytes(12) + bytes([192, 168, 1, 7])
    assert in4in6_addr.parse(address.build()) == address
