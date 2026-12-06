from dataclasses import dataclass, field
from typing import Annotated

from bytestruct import BinaryStruct, Bytes, PaddedString, u8, u16, u32, u64


_UTSNAME_LENGTH = 65
_D_NAME_LENGTH = 256


@dataclass
class utsname(BinaryStruct):
    sysname: Annotated[str, PaddedString(_UTSNAME_LENGTH)]
    nodename: Annotated[str, PaddedString(_UTSNAME_LENGTH)]
    release: Annotated[str, PaddedString(_UTSNAME_LENGTH)]
    version: Annotated[str, PaddedString(_UTSNAME_LENGTH)]
    machine: Annotated[str, PaddedString(_UTSNAME_LENGTH)]
    domainname: Annotated[str, PaddedString(_UTSNAME_LENGTH)]


@dataclass
class dirent(BinaryStruct):
    d_ino: u32
    _pad: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    d_off: u64
    d_reclen: u16
    d_type: u8
    d_name: Annotated[str, PaddedString(_D_NAME_LENGTH)]
