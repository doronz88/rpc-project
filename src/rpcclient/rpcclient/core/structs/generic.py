from dataclasses import dataclass, field
from enum import IntFlag
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

from bytestruct import BinaryStruct, Bytes, Format, PaddedString, i16, i64, u8, u16, u16be, u32, u32be, u64

from rpcclient.core.structs.consts import AF_INET, AF_INET6, AF_UNIX


if TYPE_CHECKING:
    from rpcclient.core.client import CoreClient
    from rpcclient.core.symbols_jar import Symbol

SymbolT_co = TypeVar("SymbolT_co", bound="Symbol", covariant=True)
RecordT = TypeVar("RecordT", bound=BinaryStruct)

UNIX_PATH_MAX = 104

u_char = u8
uint8_t = u8
short = i16
u_short = u16
uint32_t = u32
uint64_t = u64
u_int32_t = uint32_t
uid_t = u32
gid_t = u32
time_t = u32
long = i64
mode_t = u16


class Record(Format):
    """A fixed-size record nested inside another record: ``Annotated[timespec, Record(timespec)]``."""

    def __init__(self, record: type[BinaryStruct]) -> None:
        super().__init__(f"{record.SIZE}s")
        self.record = record

    def decode(self, value: Any) -> Any:
        return self.record.parse(value)

    def encode(self, value: Any) -> bytes:
        return value.build()


def parse_array(record: type[RecordT], data: bytes) -> list[RecordT]:
    """Parse the back-to-back records that fill `data`."""
    return [record.parse(data[offset : offset + record.SIZE]) for offset in range(0, len(data), record.SIZE)]


@dataclass
class sockaddr_in(BinaryStruct):
    sin_family: i16 = AF_INET
    sin_port: u16be = 0
    sin_addr: Annotated[bytes, Bytes(4)] = bytes(4)
    sin_zero: Annotated[bytes, Bytes(8)] = bytes(8)


@dataclass
class sockaddr_in6(BinaryStruct):
    sin6_family: i16 = AF_INET6
    sin6_port: u16be = 0
    sin6_flowinfo: u32be = 0
    sin6_addr: Annotated[bytes, Bytes(16)] = bytes(16)
    sin6_scope_id: u32be = 0


@dataclass
class sockaddr_un(BinaryStruct):
    sun_len: u8 = 0
    sun_family: u8 = AF_UNIX
    sun_path: Annotated[str, PaddedString(UNIX_PATH_MAX)] = ""


@dataclass
class sockaddr(BinaryStruct):
    sa_len: u8
    sa_family: u8


class st_flags_t(IntFlag):
    UF_NODUMP = 1
    UF_IMMUTABLE = 2
    UF_APPEND = 4
    SF_ARCHIVED = 0x00010000
    SF_IMMUTABLE = 0x00020000
    SF_APPEND = 0x00040000


@dataclass
class block_descriptor(BinaryStruct):
    reserved: u64
    size: u64


@dataclass
class block_literal(BinaryStruct):
    isa: u64
    flags: u32
    reserved: u32
    invoke: u64
    descriptor: u64


@dataclass
class hostent(BinaryStruct):
    h_name: u64
    h_aliases: u64
    h_addrtype: u32
    h_length: u32
    h_addr_list: u64


@dataclass
class ifaddrs(BinaryStruct):
    ifa_next: u64
    ifa_name: u64
    ifa_flags: u32
    _pad: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    ifa_addr: u64
    ifa_netmask: u64
    ifa_dstaddr: u64
    ifa_data: u64


@dataclass
class Dl_info:
    """dladdr()'s result, as resolved by `parse_dl_info()`."""

    dli_fname: Any
    dli_fbase: Any
    dli_sname: Any
    dli_saddr: Any


@dataclass
class _dl_info(BinaryStruct):
    dli_fname: u64
    dli_fbase: u64
    dli_sname: u64
    dli_saddr: u64


DL_INFO_SIZE = _dl_info.SIZE


async def parse_dl_info(client: "CoreClient[SymbolT_co]", data: bytes) -> Dl_info:
    """Parse a Dl_info: the names become strings (None when dladdr found none), the addresses symbols."""
    raw = _dl_info.parse(data)
    return Dl_info(
        dli_fname=await client.symbol(raw.dli_fname).peek_str() if raw.dli_fname else None,
        dli_fbase=client.symbol(raw.dli_fbase),
        dli_sname=await client.symbol(raw.dli_sname).peek_str() if raw.dli_sname else None,
        dli_saddr=client.symbol(raw.dli_saddr),
    )
