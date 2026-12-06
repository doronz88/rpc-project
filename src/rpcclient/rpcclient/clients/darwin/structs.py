import socket
import struct
from dataclasses import dataclass, field
from enum import IntFlag
from typing import Annotated, Any, NamedTuple

from bytestruct import (
    CSTRING,
    Aligned,
    Array,
    BinaryStruct,
    ByteReader,
    Bytes,
    Format,
    OpenIntEnum,
    PaddedString,
    i16,
    i32,
    i64,
    u8,
    u16,
    u16be,
    u32,
    u32be,
    u64,
)

from rpcclient.core.structs.consts import AF_INET, AF_INET6
from rpcclient.core.structs.generic import (
    UNIX_PATH_MAX,
    Record,
    gid_t,
    long,
    mode_t,
    short,
    st_flags_t,
    time_t,
    u_char,
    u_int32_t,
    u_short,
    uid_t,
    uint8_t,
    uint32_t,
    uint64_t,
)


MAXPATHLEN = 1024
_SYS_NAMELEN = 256
_U32 = struct.Struct("<I")


@dataclass
class utsname(BinaryStruct):
    sysname: Annotated[str, PaddedString(_SYS_NAMELEN)]
    nodename: Annotated[str, PaddedString(_SYS_NAMELEN)]
    release: Annotated[str, PaddedString(_SYS_NAMELEN)]
    version: Annotated[str, PaddedString(_SYS_NAMELEN)]
    machine: Annotated[str, PaddedString(_SYS_NAMELEN)]


pid_t = u32
exitcode_t = i32
ino_t = u32
dev_t = u32
off_t = u64
nlink_t = u16
blkcnt_t = u64
blksize_t = u32
ino64_t = u64
fsid_t = Annotated[list[int], Array(i32, 2)]
IO_NAME_SIZE = 1024  # sizeof(io_name_t)
io_object_t = u64
vm_prot_t = u32
vm_inherit_t = u32
boolean_t = u32
memory_object_offset_t = u64
vm_behavior_t = u32
mach_vm_address_t = u64
mach_vm_size_t = u64
integer_t = i32
natural_t = u32
mach_port_name_t = natural_t
integer_t = i32
mach_port_t = natural_t
mach_port_type_t = natural_t
mach_port_urefs_t = natural_t


@dataclass
class timespec(BinaryStruct):
    tv_sec: long
    tv_nsec: long


@dataclass
class stat32(BinaryStruct):
    st_dev: dev_t  # device inode resides on
    st_ino: ino_t  # inode's number
    st_mode: mode_t  # inode protection mode
    st_nlink: nlink_t  # number of hard links to the file
    st_uid: uid_t  # user-id of owner
    st_gid: gid_t  # group-id of owner
    st_rdev: dev_t  # device type, for special file inode
    st_atimespec: Annotated[timespec, Record(timespec)]  # time of last access
    st_mtimespec: Annotated[timespec, Record(timespec)]  # time of last data modification
    st_ctimespec: Annotated[timespec, Record(timespec)]  # time of last file status change
    st_size: off_t  # file size, in bytes
    st_blocks: blkcnt_t  # blocks allocated for file
    st_blksize: blksize_t  # optimal blocksize for I/O
    st_flags: u32  # user defined flags for file
    st_gen: u32
    st_lspare: i32
    st_qspare: Annotated[list[int], Array(i64, 2)]
    _pad1: Annotated[bytes, Bytes(24)] = field(default=bytes(24), init=False, repr=False)  # Compiled size is 144

    @property
    def st_atime(self) -> float:
        return self.st_atimespec.tv_sec + self.st_atimespec.tv_nsec / 10**9

    @property
    def st_mtime(self) -> float:
        return self.st_mtimespec.tv_sec + self.st_mtimespec.tv_nsec / 10**9

    @property
    def st_ctime(self) -> float:
        return self.st_ctimespec.tv_sec + self.st_ctimespec.tv_nsec / 10**9


@dataclass
class stat64(BinaryStruct):
    st_dev: dev_t  # device inode resides on
    st_mode: mode_t  # inode protection mode
    st_nlink: nlink_t  # number of hard links to the file
    st_ino: ino64_t  # inode's number
    st_uid: uid_t  # user-id of owner
    st_gid: gid_t  # group-id of owner
    st_rdev: dev_t  # device type, for special file inode
    _pad1: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    st_atimespec: Annotated[timespec, Record(timespec)]  # time of last access
    st_mtimespec: Annotated[timespec, Record(timespec)]  # time of last data modification
    st_ctimespec: Annotated[timespec, Record(timespec)]  # time of last file status change
    st_birthtimespec: Annotated[timespec, Record(timespec)]  # time of file creation(birth)
    st_size: off_t
    st_blocks: blkcnt_t  # blocks allocated for file
    st_blksize: blksize_t  # optimal blocksize for I/O
    st_flags: Annotated[st_flags_t, u32]  # blocks allocated for file
    st_gen: u32  # user defined flags for file
    st_lspare: i32
    st_qspare: Annotated[list[int], Array(i64, 2)]

    @property
    def st_atime(self) -> float:
        return self.st_atimespec.tv_sec + self.st_atimespec.tv_nsec / 10**9

    @property
    def st_mtime(self) -> float:
        return self.st_mtimespec.tv_sec + self.st_mtimespec.tv_nsec / 10**9

    @property
    def st_ctime(self) -> float:
        return self.st_ctimespec.tv_sec + self.st_ctimespec.tv_nsec / 10**9

    @property
    def st_btime(self) -> float:
        return self.st_birthtimespec.tv_sec + self.st_birthtimespec.tv_nsec / 10**9


MFSNAMELEN = 15  # length of fs type name, not inc. nul
MNAMELEN = 90  # length of buffer for returned name


# when _DARWIN_FEATURE_64_BIT_INODE is NOT defined
@dataclass
class statfs32(BinaryStruct):
    f_otype: i16  # type of file system (reserved: zero)
    f_oflags: i16  # copy of mount flags (reserved: zero)
    _pad1: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    f_bsize: u64  # fundamental file system block size
    f_iosize: u64  # optimal transfer block size
    f_blocks: u64  # total data blocks in file system
    f_bfree: u64  # free blocks in fs
    f_bavail: u64  # free blocks avail to non-superuser
    f_files: u64  # total file nodes in file system
    f_ffree: u64  # free file nodes in fs
    f_fsid: fsid_t  # file system id
    f_owner: uid_t  # user that mounted the file system
    _pad2: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    f_reserved1: i16  # reserved for future use
    f_type: i16  # type of file system (reserved)
    _pad3: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    f_flags: u64  # copy of mount flags
    f_reserved2: u64  # reserved for future use
    f_fstypename: Annotated[str, PaddedString(MFSNAMELEN)]  # fs type name
    f_mntonname: Annotated[str, PaddedString(MNAMELEN)]  # directory on which mounted
    f_mntfromname: Annotated[str, PaddedString(MNAMELEN)]  # mounted file system
    f_reserved3: u8  # reserved for future use
    f_reserved4: u64  # reserved for future use


MFSTYPENAMELEN = 16  # length of fs type name including null
MNAMELEN = MAXPATHLEN


# when _DARWIN_FEATURE_64_BIT_INODE is defined
@dataclass
class statfs64(BinaryStruct):
    f_bsize: u32  # fundamental file system block size
    f_iosize: i32  # optimal transfer block size
    f_blocks: u64  # total data blocks in file system
    f_bfree: u64  # free blocks in fs
    f_bavail: u64  # free blocks avail to non-superuser
    f_files: u64  # total file nodes in file system
    f_ffree: u64  # free file nodes in fs
    f_fsid: fsid_t  # file system id
    f_owner: uid_t  # user that mounted the filesystem
    f_type: u32  # type of filesystem
    f_flags: u32  # copy of mount exported flags
    f_fssubtype: u32  # fs sub-type (flavor)
    f_fstypename: Annotated[str, PaddedString(MFSTYPENAMELEN)]  # fs type name
    f_mntonname: Annotated[str, PaddedString(MAXPATHLEN)]  # directory on which mounted
    f_mntfromname: Annotated[str, PaddedString(MAXPATHLEN)]  # mounted filesystem
    f_reserved: Annotated[list[int], Array(u32, 8)]  # For future use


PROC_ALL_PIDS = 1

# Flavors for proc_pidinfo()
PROC_PIDLISTFDS = 1
PROC_PIDTASKALLINFO = 2
PROC_PIDTBSDINFO = 3
PROC_PIDTASKINFO = 4
PROC_PIDTHREADINFO = 5
PROC_PIDLISTTHREADS = 6
PROC_PIDREGIONINFO = 7
PROC_PIDREGIONPATHINFO = 8
PROC_PIDVNODEPATHINFO = 9
PROC_PIDTHREADPATHINFO = 10
PROC_PIDPATHINFO = 11
PROC_PIDWORKQUEUEINFO = 12
PROC_PIDT_SHORTBSDINFO = 13
PROC_PIDLISTFILEPORTS = 14
PROC_PIDTHREADID64INFO = 15
PROC_PID_RUSAGE = 16
PROC_PIDUNIQIDENTIFIERINFO = 17
PROC_PIDT_BSDINFOWITHUNIQID = 18
PROC_PIDARCHINFO = 19
PROC_PIDCOALITIONINFO = 20
PROC_PIDNOTEEXIT = 21
PROC_PIDREGIONPATHINFO2 = 22
PROC_PIDREGIONPATHINFO3 = 23

# Flavors for proc_pidfdinfo
PROC_PIDFDVNODEINFO = 1
PROC_PIDFDVNODEPATHINFO = 2
PROC_PIDFDSOCKETINFO = 3
PROC_PIDFDPSEMINFO = 4
PROC_PIDFDPSHMINFO = 5
PROC_PIDFDPIPEINFO = 6
PROC_PIDFDKQUEUEINFO = 7
PROC_PIDFDATALKINFO = 8

# Flavors for proc_pidfileportinfo
PROC_PIDFILEPORTVNODEPATHINFO = 2  # out: vnode_fdinfowithpath
PROC_PIDFILEPORTPSHMINFO = 5  # out: pshm_fdinfo
PROC_PIDFILEPORTPIPEINFO = 6  # out: pipe_fdinfo
# used for proc_setcontrol
PROC_SELFSET_PCONTROL = 1
PROC_SELFSET_THREADNAME = 2
PROC_SELFSET_VMRSRCOWNER = 3
PROC_SELFSET_DELAYIDLESLEEP = 4
# used for proc_dirtycontrol
PROC_DIRTYCONTROL_TRACK = 1
PROC_DIRTYCONTROL_SET = 2
PROC_DIRTYCONTROL_GET = 3
PROC_DIRTYCONTROL_CLEAR = 4
# proc_track_dirty() flags
PROC_DIRTY_TRACK = 0x1
PROC_DIRTY_ALLOW_IDLE_EXIT = 0x2
PROC_DIRTY_DEFER = 0x4
PROC_DIRTY_LAUNCH_IN_PROGRESS = 0x8
# proc_get_dirty() flags
PROC_DIRTY_TRACKED = 0x1
PROC_DIRTY_ALLOWS_IDLE_EXIT = 0x2
PROC_DIRTY_IS_DIRTY = 0x4
PROC_DIRTY_LAUNCH_IS_IN_PROGRESS = 0x8

# Flavors for proc_pidoriginatorinfo
PROC_PIDORIGINATOR_UUID = 0x1
PROC_PIDORIGINATOR_BGSTATE = 0x2
# __proc_info() call numbers
PROC_INFO_CALL_LISTPIDS = 0x1
PROC_INFO_CALL_PIDINFO = 0x2
PROC_INFO_CALL_PIDFDINFO = 0x3
PROC_INFO_CALL_KERNMSGBUF = 0x4
PROC_INFO_CALL_SETCONTROL = 0x5
PROC_INFO_CALL_PIDFILEPORTINFO = 0x6
PROC_INFO_CALL_TERMINATE = 0x7
PROC_INFO_CALL_DIRTYCONTROL = 0x8
PROC_INFO_CALL_PIDRUSAGE = 0x9
PROC_INFO_CALL_PIDORIGINATORINFO = 0xA

# defns of process file desc type
PROX_FDTYPE_ATALK = 0
PROX_FDTYPE_VNODE = 1
PROX_FDTYPE_SOCKET = 2
PROX_FDTYPE_PSHM = 3
PROX_FDTYPE_PSEM = 4
PROX_FDTYPE_KQUEUE = 5
PROX_FDTYPE_PIPE = 6
PROX_FDTYPE_FSEVENTS = 7


class pbi_flags_t(IntFlag):
    # pbi_flags values
    PROC_FLAG_SYSTEM = 1  # System process
    PROC_FLAG_TRACED = 2  # process currently being traced, possibly by gdb
    PROC_FLAG_INEXIT = 4  # process is working its way in exit()
    PROC_FLAG_PPWAIT = 8
    PROC_FLAG_LP64 = 0x10  # 64bit process
    PROC_FLAG_SLEADER = 0x20  # The process is the session leader
    PROC_FLAG_CTTY = 0x40  # process has a control tty
    PROC_FLAG_CONTROLT = 0x80  # Has a controlling terminal
    PROC_FLAG_THCWD = 0x100  # process has a thread with cwd
    # process control bits for resource starvation
    PROC_FLAG_PC_THROTTLE = 0x200
    # In resource starvation situations, this process is to be throttled
    PROC_FLAG_PC_SUSP = 0x400  # In resource starvation situations, this process is to be suspended
    PROC_FLAG_PC_KILL = 0x600  # In resource starvation situations, this process is to be terminated
    PROC_FLAG_PC_MASK = 0x600
    # process action bits for resource starvation
    PROC_FLAG_PA_THROTTLE = 0x800  # The process is currently throttled due to resource starvation
    PROC_FLAG_PA_SUSP = 0x1000  # The process is currently suspended due to resource starvation
    PROC_FLAG_PSUGID = 0x2000  # process has set privileges since last exec
    PROC_FLAG_EXEC = 0x4000  # process has called exec
    PROC_FLAG_DARWINBG = 0x8000  # process in darwin background
    PROC_FLAG_EXT_DARWINBG = 0x10000  # process in darwin background - external enforcement
    PROC_FLAG_IOS_APPLEDAEMON = 0x20000  # Process is apple daemon
    PROC_FLAG_DELAYIDLESLEEP = 0x40000  # Process is marked to delay idle sleep on disk IO
    PROC_FLAG_IOS_IMPPROMOTION = 0x80000  # Process is daemon which receives importane donation
    PROC_FLAG_ADAPTIVE = 0x100000  # Process is adaptive
    PROC_FLAG_ADAPTIVE_IMPORTANT = 0x200000  # Process is adaptive, and is currently important
    PROC_FLAG_IMPORTANCE_DONOR = 0x400000  # Process is marked as an importance donor
    PROC_FLAG_SUPPRESSED = 0x800000  # Process is suppressed
    PROC_FLAG_APPLICATION = 0x1000000  # Process is an application
    PROC_FLAG_IOS_APPLICATION = 0x1000000  # Process is an application


MAXCOMLEN = 16


@dataclass
class proc_bsdinfo(BinaryStruct):
    pbi_flags: Annotated[pbi_flags_t, u32]  # 64bit emulated etc
    pbi_status: u32
    pbi_xstatus: u32
    pbi_pid: u32
    pbi_ppid: u32
    pbi_uid: uid_t
    pbi_gid: gid_t
    pbi_ruid: uid_t
    pbi_rgid: gid_t
    pbi_svuid: uid_t
    pbi_svgid: gid_t
    rfu_1: u32  # reserved
    pbi_comm: Annotated[str, PaddedString(MAXCOMLEN, errors="replace")]
    pbi_name: Annotated[str, PaddedString(2 * MAXCOMLEN, errors="replace")]  # empty if no name is registered
    pbi_nfiles: u32
    pbi_pgid: u32
    pbi_pjobc: u32
    e_tdev: u32  # controlling tty dev
    e_tpgid: u32  # tty process group id
    pbi_nice: i32
    pbi_start_tvsec: u64
    pbi_start_tvusec: u64


@dataclass
class proc_taskinfo(BinaryStruct):
    pti_virtual_size: u64  # virtual memory size (bytes)
    pti_resident_size: u64  # resident memory size (bytes)
    pti_total_user: u64  # total time
    pti_total_system: u64
    pti_threads_user: u64  # existing threads only
    pti_threads_system: u64
    pti_policy: i32  # default policy for new threads
    pti_faults: i32  # number of page faults
    pti_pageins: i32  # number of actual pageins
    pti_cow_faults: i32  # number of copy-on-write faults
    pti_messages_sent: i32  # number of messages sent
    pti_messages_received: i32  # number of messages received
    pti_syscalls_mach: i32  # number of mach system calls
    pti_syscalls_unix: i32  # number of unix system calls
    pti_csw: i32  # number of context switches
    pti_threadnum: i32  # number of threads in the task
    pti_numrunning: i32  # number of running threads
    pti_priority: i32  # task priority


@dataclass
class proc_taskallinfo(BinaryStruct):
    pbsd: Annotated[proc_bsdinfo, Record(proc_bsdinfo)]
    ptinfo: Annotated[proc_taskinfo, Record(proc_taskinfo)]


@dataclass
class proc_regioninfo(BinaryStruct):
    pri_protection: u32
    pri_max_protection: u32
    pri_inheritance: u32
    pri_flags: u32  # shared, external pager, is submap
    pri_offset: u64
    pri_behavior: u32
    pri_user_wired_count: u32
    pri_user_tag: u32
    pri_pages_resident: u32
    pri_pages_shared_now_private: u32
    pri_pages_swapped_out: u32
    pri_pages_dirtied: u32
    pri_ref_count: u32
    pri_shadow_depth: u32
    pri_share_mode: u32
    pri_private_pages_resident: u32
    pri_shared_pages_resident: u32
    pri_obj_id: u32
    pri_depth: u32
    pri_address: u64
    pri_size: u64


@dataclass
class proc_fdinfo(BinaryStruct):
    proc_fd: i32
    proc_fdtype: u32


@dataclass
class proc_fileinfo(BinaryStruct):
    fi_openflags: u32
    fi_status: u32
    fi_offset: off_t
    fi_type: i32
    fi_guardflags: u32


@dataclass
class vinfo_stat(BinaryStruct):
    vst_dev: u32
    vst_mode: u16
    vst_nlink: u16
    vst_ino: u64
    vst_uid: uid_t
    vst_gid: gid_t
    vst_atime: i64
    vst_atimensec: i64
    vst_mtime: i64
    vst_mtimensec: i64
    vst_ctime: i64
    vst_ctimensec: i64
    vst_birthtime: i64
    vst_birthtimensec: i64
    vst_size: off_t
    vst_blocks: i64
    vst_blksize: i32
    vst_flags: u32
    vst_gen: u32
    vst_rdev: u32
    vst_qspare: Annotated[list[int], Array(i64, 2)]


@dataclass
class vnode_info(BinaryStruct):
    vi_stat: Annotated[vinfo_stat, Record(vinfo_stat)]
    vi_type: i32
    vi_pad: i32
    vi_fsid: fsid_t


@dataclass
class vnode_info_path(BinaryStruct):
    vip_vi: Annotated[vnode_info, Record(vnode_info)]
    vip_path: Annotated[str, PaddedString(MAXPATHLEN, errors="replace")]


@dataclass
class vnode_fdinfowithpath(BinaryStruct):
    pfi: Annotated[proc_fileinfo, Record(proc_fileinfo)]
    pvip: Annotated[vnode_info_path, Record(vnode_info_path)]


@dataclass
class proc_vnodepathinfo(BinaryStruct):
    pvi_cdir: Annotated[vnode_info_path, Record(vnode_info_path)]
    pvi_rdir: Annotated[vnode_info_path, Record(vnode_info_path)]


RUSAGE_INFO_V4 = 4


@dataclass
class rusage_info_v4(BinaryStruct):
    ri_uuid: Annotated[bytes, Bytes(16)]
    ri_user_time: uint64_t
    ri_system_time: uint64_t
    ri_pkg_idle_wkups: uint64_t
    ri_interrupt_wkups: uint64_t
    ri_pageins: uint64_t
    ri_wired_size: uint64_t
    ri_resident_size: uint64_t
    ri_phys_footprint: uint64_t
    ri_proc_start_abstime: uint64_t
    ri_proc_exit_abstime: uint64_t
    ri_child_user_time: uint64_t
    ri_child_system_time: uint64_t
    ri_child_pkg_idle_wkups: uint64_t
    ri_child_interrupt_wkups: uint64_t
    ri_child_pageins: uint64_t
    ri_child_elapsed_abstime: uint64_t
    ri_diskio_bytesread: uint64_t
    ri_diskio_byteswritten: uint64_t
    ri_cpu_time_qos_default: uint64_t
    ri_cpu_time_qos_maintenance: uint64_t
    ri_cpu_time_qos_background: uint64_t
    ri_cpu_time_qos_utility: uint64_t
    ri_cpu_time_qos_legacy: uint64_t
    ri_cpu_time_qos_user_initiated: uint64_t
    ri_cpu_time_qos_user_interactive: uint64_t
    ri_billed_system_time: uint64_t
    ri_serviced_system_time: uint64_t
    ri_logical_writes: uint64_t
    ri_lifetime_max_phys_footprint: uint64_t
    ri_instructions: uint64_t
    ri_cycles: uint64_t
    ri_billed_energy: uint64_t
    ri_serviced_energy: uint64_t
    ri_interval_max_phys_footprint: uint64_t
    ri_runnable_time: uint64_t


@dataclass
class memorystatus_priority_entry_t(BinaryStruct):
    pid: pid_t
    priority: i32
    user_data: uint64_t
    limit: i32
    state: uint32_t


@dataclass
class sockbuf_info(BinaryStruct):
    sbi_cc: uint32_t
    sbi_hiwat: uint32_t  # SO_RCVBUF, SO_SNDBUF
    sbi_mbcnt: uint32_t
    sbi_mbmax: uint32_t
    sbi_lowat: uint32_t
    sbi_flags: short
    sbi_timeo: short


# TCP Sockets

TSI_T_REXMT = 0  # retransmit
TSI_T_PERSIST = 1  # retransmit persistence
TSI_T_KEEP = 2  # keep alive
TSI_T_2MSL = 3  # 2*msl quiet time timer
TSI_T_NTIMERS = 4


class _Ipv4String(Format):
    """A 4-byte IPv4 address, parsed into its dotted form."""

    def __init__(self) -> None:
        super().__init__("4s")

    def decode(self, value: Any) -> str:
        return socket.inet_ntoa(value)

    def encode(self, value: Any) -> bytes:
        return socket.inet_aton(value)


@dataclass
class in4in6_addr(BinaryStruct):
    i46a_pad32: Annotated[list[int], Array(u_int32_t, 3)]
    i46a_addr4: Annotated[str, _Ipv4String()]


@dataclass
class in_sockinfo_addr(BinaryStruct):
    """The address union of in_sockinfo: an IPv4 address in its last 4 bytes, or an IPv6 one in all 16."""

    raw: Annotated[bytes, Bytes(16)]

    @property
    def ina_46(self) -> in4in6_addr:
        return in4in6_addr.parse(self.raw)

    @property
    def ina_6(self) -> str:
        return socket.inet_ntop(socket.AF_INET6, self.raw)


@dataclass
class in_sockinfo_v4(BinaryStruct):
    in4_tos: u_char
    _pad1: Annotated[bytes, Bytes(3)] = field(default=bytes(3), init=False, repr=False)


@dataclass
class in_sockinfo_v6(BinaryStruct):
    in6_hlim: uint8_t
    _pad1: Annotated[bytes, Bytes(3)] = field(default=bytes(3), init=False, repr=False)
    in6_cksum: i32
    in6_ifindex: u_short
    in6_hops: short


@dataclass
class in_sockinfo(BinaryStruct):
    insi_fport: u16be
    _pad1: Annotated[bytes, Bytes(2)] = field(default=bytes(2), init=False, repr=False)
    insi_lport: u16be
    _pad2: Annotated[bytes, Bytes(2)] = field(default=bytes(2), init=False, repr=False)
    insi_gencnt: uint64_t
    insi_flags: uint32_t
    insi_flow: uint32_t
    insi_vflag: uint8_t
    insi_ip_ttl: uint8_t
    _pad3: Annotated[bytes, Bytes(2)] = field(default=bytes(2), init=False, repr=False)
    rfu_1: uint32_t
    # protocol dependent part
    insi_faddr: Annotated[in_sockinfo_addr, Record(in_sockinfo_addr)]
    insi_laddr: Annotated[in_sockinfo_addr, Record(in_sockinfo_addr)]
    insi_v4: Annotated[in_sockinfo_v4, Record(in_sockinfo_v4)]
    insi_v6: Annotated[in_sockinfo_v6, Record(in_sockinfo_v6)]


@dataclass
class tcp_sockinfo(BinaryStruct):
    tcpsi_ini: Annotated[in_sockinfo, Record(in_sockinfo)]
    tcpsi_state: i32
    tcpsi_timer: Annotated[list[int], Array(i32, TSI_T_NTIMERS)]
    tcpsi_mss: i32
    tcpsi_flags: uint32_t
    rfu_1: uint32_t  # reserved
    tcpsi_tp: uint64_t  # opaque handle of TCP protocol control block


SOCK_MAXADDRLEN = 255

# Unix Domain Sockets


# we can't use sockaddr_un since the sun_path may contain utf8 invalid characters
@dataclass
class sockaddr_un_raw(BinaryStruct):
    sun_len: u8
    sun_family: u8
    sun_path: Annotated[str, PaddedString(UNIX_PATH_MAX, errors="replace")]


@dataclass
class un_sockinfo_addr(BinaryStruct):
    """The address union of un_sockinfo."""

    ua_dummy: Annotated[bytes, Bytes(SOCK_MAXADDRLEN)]

    @property
    def ua_sun(self) -> sockaddr_un_raw:
        return sockaddr_un_raw.parse(self.ua_dummy)


@dataclass
class un_sockinfo(BinaryStruct):
    unsi_conn_so: uint64_t
    unsi_conn_pcb: uint64_t
    unsi_addr: Annotated[un_sockinfo_addr, Record(un_sockinfo_addr)]
    unsi_caddr: Annotated[un_sockinfo_addr, Record(un_sockinfo_addr)]
    _pad1: Annotated[bytes, Bytes(2)] = field(default=bytes(2), init=False, repr=False)


IF_NAMESIZE = 16

# PF_NDRV Sockets


@dataclass
class ndrv_info(BinaryStruct):
    ndrvsi_if_family: uint32_t
    ndrvsi_if_unit: uint32_t
    ndrvsi_if_name: Annotated[bytes, Bytes(IF_NAMESIZE)]


# Kernel Event Sockets


@dataclass
class kern_event_info(BinaryStruct):
    kesi_vendor_code_filter: uint32_t
    kesi_class_filter: uint32_t
    kesi_subclass_filter: uint32_t


# Kernel Control Sockets

MAX_KCTL_NAME = 96


@dataclass
class kern_ctl_info(BinaryStruct):
    kcsi_id: uint32_t
    kcsi_reg_unit: uint32_t
    kcsi_flags: uint32_t
    kcsi_recvbufsize: uint32_t
    kcsi_sendbufsize: uint32_t
    kcsi_unit: uint32_t
    kcsi_name: Annotated[bytes, Bytes(MAX_KCTL_NAME)]


class so_kind_t(OpenIntEnum):
    SOCKINFO_GENERIC = 0
    SOCKINFO_IN = 1
    SOCKINFO_TCP = 2
    SOCKINFO_UN = 3
    SOCKINFO_NDRV = 4
    SOCKINFO_KERN_EVENT = 5
    SOCKINFO_KERN_CTL = 6


class so_family_t(OpenIntEnum):
    AF_INET = AF_INET
    AF_INET6 = AF_INET6


@dataclass
class socket_info(BinaryStruct):
    soi_stat: Annotated[vinfo_stat, Record(vinfo_stat)]
    soi_so: uint64_t  # opaque handle of socket
    soi_pcb: uint64_t  # opaque handle of protocol control block
    soi_type: i32
    soi_protocol: i32
    soi_family: Annotated[so_family_t, u32]
    soi_options: short
    soi_linger: short
    soi_state: short
    soi_qlen: short
    soi_incqlen: short
    soi_qlimit: short
    soi_timeo: short
    soi_error: u_short
    soi_oobmark: uint32_t
    soi_rcv: Annotated[sockbuf_info, Record(sockbuf_info)]
    soi_snd: Annotated[sockbuf_info, Record(sockbuf_info)]
    soi_kind: Annotated[so_kind_t, u32]
    rfu_1: uint32_t  # reserved
    # the protocol dependent part, as parsed by parse_socket_fdinfo()
    soi_proto: Any = None


SOCKET_INFO_PROTOCOLS: dict[int, type[BinaryStruct]] = {
    so_kind_t.SOCKINFO_IN: in_sockinfo,
    so_kind_t.SOCKINFO_TCP: tcp_sockinfo,
    so_kind_t.SOCKINFO_UN: un_sockinfo,
    so_kind_t.SOCKINFO_NDRV: ndrv_info,
    so_kind_t.SOCKINFO_KERN_EVENT: kern_event_info,
    so_kind_t.SOCKINFO_KERN_CTL: kern_ctl_info,
}


@dataclass
class socket_fdinfo(BinaryStruct):
    pfi: Annotated[proc_fileinfo, Record(proc_fileinfo)]
    psi: Annotated[socket_info, Record(socket_info)]


def parse_socket_fdinfo(data: bytes) -> socket_fdinfo:
    """Parse a socket_fdinfo, with the protocol part its `soi_kind` selects in `psi.soi_proto`."""
    info = socket_fdinfo.parse(data)
    protocol = SOCKET_INFO_PROTOCOLS.get(info.psi.soi_kind)
    if protocol is not None:
        info.psi.soi_proto = protocol.parse(data[socket_fdinfo.SIZE :])
    return info


@dataclass
class pipe_info(BinaryStruct):
    pipe_stat: Annotated[vinfo_stat, Record(vinfo_stat)]
    pipe_handle: uint64_t
    pipe_peerhandle: uint64_t
    pipe_status: i32
    rfu_1: i32  # reserved


@dataclass
class pipe_fdinfo(BinaryStruct):
    pfi: Annotated[proc_fileinfo, Record(proc_fileinfo)]
    pipeinfo: Annotated[pipe_info, Record(pipe_info)]


@dataclass
class pshm_info(BinaryStruct):
    pshm_stat: Annotated[vinfo_stat, Record(vinfo_stat)]
    pshm_mappaddr: uint64_t
    pshm_name: Annotated[str, PaddedString(MAXPATHLEN, errors="replace")]


@dataclass
class pshm_fdinfo(BinaryStruct):
    pfi: Annotated[proc_fileinfo, Record(proc_fileinfo)]
    pshminfo: Annotated[pshm_info, Record(pshm_info)]


@dataclass
class vm_region_basic_info(BinaryStruct):
    protection: vm_prot_t
    max_protection: vm_prot_t
    inheritance: vm_inherit_t
    shared: boolean_t
    reserved: boolean_t
    _pad1: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    offset: memory_object_offset_t
    behavior: vm_behavior_t
    user_wired_count: u16


@dataclass
class vm_region_basic_info_64(BinaryStruct):
    # the kernel packs this struct to 4 bytes, so `offset` isn't aligned to 8
    protection: vm_prot_t
    max_protection: vm_prot_t
    inheritance: vm_inherit_t
    shared: boolean_t
    reserved: boolean_t
    offset: memory_object_offset_t
    behavior: vm_behavior_t
    user_wired_count: u16
    _pad1: Annotated[bytes, Bytes(2)] = field(default=bytes(2), init=False, repr=False)


VM_REGION_BASIC_INFO_COUNT_64 = vm_region_basic_info_64.SIZE // 4
vm_region_basic_info_data_t = vm_region_basic_info


@dataclass
class task_dyld_info(BinaryStruct):
    all_image_info_addr: mach_vm_address_t
    all_image_info_size: mach_vm_size_t
    all_image_info_format: integer_t


@dataclass
class task_vm_info(BinaryStruct):
    virtual_size: mach_vm_size_t
    region_count: integer_t
    page_size: integer_t
    resident_size: mach_vm_size_t
    resident_size_peak: mach_vm_size_t
    device: mach_vm_size_t
    device_peak: mach_vm_size_t
    internal: mach_vm_size_t
    internal_peak: mach_vm_size_t
    external: mach_vm_size_t
    external_peak: mach_vm_size_t
    reusable: mach_vm_size_t
    reusable_peak: mach_vm_size_t
    purgeable_volatile_pmap: mach_vm_size_t
    purgeable_volatile_resident: mach_vm_size_t
    purgeable_volatile_virtual: mach_vm_size_t
    compressed: mach_vm_size_t
    compressed_peak: mach_vm_size_t
    compressed_lifetime: mach_vm_size_t
    phys_footprint: mach_vm_size_t
    min_address: mach_vm_address_t
    max_address: mach_vm_address_t
    ledger_phys_footprint_peak: i64
    ledger_purgeable_nonvolatile: i64
    ledger_purgeable_novolatile_compressed: i64
    ledger_purgeable_volatile: i64
    ledger_purgeable_volatile_compressed: i64
    ledger_tag_network_nonvolatile: i64
    ledger_tag_network_nonvolatile_compressed: i64
    ledger_tag_network_volatile: i64
    ledger_tag_network_volatile_compressed: i64
    ledger_tag_media_footprint: i64
    ledger_tag_media_footprint_compressed: i64
    ledger_tag_media_nofootprint: i64
    ledger_tag_media_nofootprint_compressed: i64
    ledger_tag_graphics_footprint: i64
    ledger_tag_graphics_footprint_compressed: i64
    ledger_tag_graphics_nofootprint: i64
    ledger_tag_graphics_nofootprint_compressed: i64
    ledger_tag_neural_footprint: i64
    ledger_tag_neural_footprint_compressed: i64
    ledger_tag_neural_nofootprint: i64
    ledger_tag_neural_nofootprint_compressed: i64
    limit_bytes_remaining: uint64_t
    decompressions: integer_t
    ledger_swapins: i64
    ledger_tag_neural_nofootprint_total: i64
    ledger_tag_neural_nofootprint_peak: i64


@dataclass
class uuid_t(BinaryStruct):
    time_low: u64
    time_mid: u32
    time_hi_and_version: u32
    clock_seq_hi_and_reserved: u8
    clock_seq_low: u8
    node: Annotated[list[int], Array(u8, 6)]


@dataclass
class dyld_image_info_t(BinaryStruct):
    imageLoadAddress: u64
    imageFilePath: u64
    imageFileModDate: u64


@dataclass
class all_image_infos_t(BinaryStruct):
    version: u32
    infoArrayCount: u32
    infoArray: u64


task_dyld_info_data_t = task_dyld_info
TASK_DYLD_INFO_COUNT = task_dyld_info_data_t.SIZE / 4

task_vm_info_data_t = task_vm_info
TASK_VM_INFO_COUNT = task_vm_info_data_t.SIZE / 4


@dataclass
class STRUCT_ARM_THREAD_STATE64(BinaryStruct):
    x: Annotated[list[int], Array(uint64_t, 29)]
    fp: uint64_t = 0
    lr: uint64_t = 0
    sp: uint64_t = 0
    pc: uint64_t = 0
    cpsr: uint32_t = 0
    _pad1: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)


arm_thread_state64_t = STRUCT_ARM_THREAD_STATE64
ARM_THREAD_STATE64_COUNT = arm_thread_state64_t.SIZE // 4


@dataclass
class STRUCT_X86_THREAD_STATE32(BinaryStruct):
    eax: i32
    ebx: i32
    ecx: i32
    edx: i32
    edi: i32
    esi: i32
    ebp: i32
    esp: i32
    ss: i32
    eflags: i32
    eip: i32
    cs: i32
    ds: i32
    es: i32
    fs: i32
    gs: i32


x86_thread_state32_t = STRUCT_X86_THREAD_STATE32


@dataclass
class STRUCT_X86_THREAD_STATE64(BinaryStruct):
    rax: uint64_t
    rbx: uint64_t
    rcx: uint64_t
    rdx: uint64_t
    rdi: uint64_t
    rsi: uint64_t
    rbp: uint64_t
    rsp: uint64_t
    r8: uint64_t
    r9: uint64_t
    r10: uint64_t
    r11: uint64_t
    r12: uint64_t
    r13: uint64_t
    r14: uint64_t
    r15: uint64_t
    rip: uint64_t
    rflags: uint64_t
    cs: uint64_t
    fs: uint64_t
    gs: uint64_t


x86_thread_state64_t = STRUCT_X86_THREAD_STATE64

suseconds_t = uint32_t


@dataclass
class timeval(BinaryStruct):
    tv_sec: time_t
    _pad1: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)
    tv_usec: suseconds_t
    _pad2: Annotated[bytes, Bytes(4)] = field(default=bytes(4), init=False, repr=False)


@dataclass
class procargs2_t:
    argc: int
    executable: str
    argv: list[str]
    environ_apple: list[str]


def parse_procargs2(data: bytes) -> procargs2_t:
    """Parse the KERN_PROCARGS2 buffer: argc, the executable path (padded to 4 bytes), argv, then the rest."""
    reader = ByteReader(data)
    argc = reader.unpack_one(_U32)
    executable = Aligned(4, CSTRING).read(reader)
    argv = [CSTRING.read(reader) for _ in range(argc)]
    # whatever follows the last terminator isn't a string
    rest = reader.read_all().rpartition(b"\x00")[0]
    environ_apple = [s.decode() for s in rest.split(b"\x00") if s] if rest else []
    return procargs2_t(argc, executable, argv, environ_apple)


# See: https://opensource.apple.com/source/xnu/xnu-7195.81.3/EXTERNAL_HEADERS/mach-o/loader.h
LC_REQ_DYLD = 0x80000000


class LOAD_COMMAND_TYPE(OpenIntEnum):
    LC_SEGMENT = 0x1
    LC_SYMTAB = 0x2
    LC_SYMSEG = 0x3
    LC_THREAD = 0x4
    LC_UNIXTHREAD = 0x5
    LC_LOADFVMLIB = 0x6
    LC_IDFVMLIB = 0x7
    LC_IDENT = 0x8
    LC_FVMFILE = 0x9
    LC_PREPAGE = 0xA
    LC_DYSYMTAB = 0xB
    LC_LOAD_DYLIB = 0xC
    LC_ID_DYLIB = 0xD
    LC_LOAD_DYLINKER = 0xE
    LC_ID_DYLINKER = 0xF
    LC_PREBOUND_DYLIB = 0x10
    LC_ROUTINES = 0x11
    LC_SUB_FRAMEWORK = 0x12
    LC_SUB_UMBRELLA = 0x13
    LC_SUB_CLIENT = 0x14
    LC_SUB_LIBRARY = 0x15
    LC_TWOLEVEL_HINTS = 0x16
    LC_PREBIND_CKSUM = 0x17
    LC_LOAD_WEAK_DYLIB = 0x18 | LC_REQ_DYLD
    LC_SEGMENT_64 = 0x19
    LC_ROUTINES_64 = 0x1A
    LC_UUID = 0x1B
    LC_RPATH = 0x1C | LC_REQ_DYLD
    LC_CODE_SIGNATURE = 0x1D
    LC_SEGMENT_SPLIT_INFO = 0x1E
    LC_REEXPORT_DYLIB = 0x1F | LC_REQ_DYLD
    LC_LAZY_LOAD_DYLIB = 0x20
    LC_ENCRYPTION_INFO = 0x21
    LC_DYLD_INFO = 0x22
    LC_DYLD_INFO_ONLY = 0x22 | LC_REQ_DYLD
    LC_LOAD_UPWARD_DYLIB = 0x23 | LC_REQ_DYLD
    LC_VERSION_MIN_MACOSX = 0x24
    LC_VERSION_MIN_IPHONEOS = 0x25
    LC_FUNCTION_STARTS = 0x26
    LC_DYLD_ENVIRONMENT = 0x27
    LC_MAIN = 0x28 | LC_REQ_DYLD
    LC_DATA_IN_CODE = 0x29
    LC_SOURCE_VERSION = 0x2A
    LC_DYLIB_CODE_SIGN_DRS = 0x2B
    LC_ENCRYPTION_INFO_64 = 0x2C
    LC_LINKER_OPTION = 0x2D
    LC_LINKER_OPTIMIZATION_HINT = 0x2E
    LC_VERSION_MIN_TVOS = 0x2F
    LC_VERSION_MIN_WATCHOS = 0x30
    LC_NOTE = 0x31
    LC_BUILD_VERSION = 0x32
    LC_DYLD_EXPORTS_TRIE = 0x33 | LC_REQ_DYLD
    LC_DYLD_CHAINED_FIXUPS = 0x34 | LC_REQ_DYLD
    LC_FILESET_ENTRY = 0x35 | LC_REQ_DYLD


# Load commands:
# reference - https://opensource.apple.com/source/xnu/xnu-2050.18.24/EXTERNAL_HEADERS/mach-o/loader.h

FAT_MAGIC = 0xCAFEBABE
FAT_CIGAM = 0xBEBAFECA

cpu_type_t = u32
cpu_subtype_t = u32


class version_t(NamedTuple):
    major: int
    minor: int
    bug: int


class _Version(Format):
    """A Mach-O X.Y.Z version, packed as xxxx.yy.zz nibbles."""

    def __init__(self) -> None:
        super().__init__("I")

    def decode(self, value: Any) -> version_t:
        return version_t(value >> 16, (value >> 8) & 0xFF, value & 0xFF)

    def encode(self, value: Any) -> int:
        return value[0] << 16 | value[1] << 8 | value[2]


@dataclass
class segment_command_t(BinaryStruct):
    segname: Annotated[str, PaddedString(16)]
    vmaddr: u64
    vmsize: u64
    fileoff: u64
    filesize: u64
    maxprot: u32
    initprot: u32
    nsects: u32
    flags: u32


@dataclass
class uuid_command_t(BinaryStruct):
    uuid: Annotated[list[int], Array(u8, 16)]


@dataclass
class build_tool_version(BinaryStruct):
    tool: u32
    version: u32


@dataclass
class build_version_command_t(BinaryStruct):
    clients: u32
    minos: Annotated[version_t, _Version()]
    sdk: Annotated[version_t, _Version()]
    ntools: u32


@dataclass
class encryption_info_command(BinaryStruct):
    cryptoff: u32  # file offset of encrypted range
    cryptsize: u32  # file size of encrypted range
    cryptid: u32  # which encryption system, 0 means not-encrypted yet


@dataclass
class encryption_info_command_64(BinaryStruct):
    cryptoff: u32  # file offset of encrypted range
    cryptsize: u32  # file size of encrypted range
    cryptid: u32  # which encryption system, 0 means not-encrypted yet
    _pad: u32


LOAD_COMMANDS: dict[int, type[BinaryStruct]] = {
    LOAD_COMMAND_TYPE.LC_BUILD_VERSION: build_version_command_t,
    LOAD_COMMAND_TYPE.LC_UUID: uuid_command_t,
    LOAD_COMMAND_TYPE.LC_SEGMENT_64: segment_command_t,
    LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO_64: encryption_info_command_64,
    LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO: encryption_info_command,
}


@dataclass
class load_command_t(BinaryStruct):
    cmd: Annotated[LOAD_COMMAND_TYPE, u32]
    cmdsize: u32
    # offset of the command's data from the Mach-O header
    data_offset: int = 0
    # the parsed command for the types in LOAD_COMMANDS, its raw bytes for the others
    data: Any = None


@dataclass
class mach_header_t(BinaryStruct):
    magic: u32
    cputype: cpu_type_t
    cpusubtype: cpu_subtype_t
    filetype: u32
    ncmds: u32
    sizeofcmds: u32
    flags: u32
    reserved: u32
    load_commands: list[load_command_t] = field(default_factory=list)


def parse_mach_header(data: bytes) -> mach_header_t:
    """Parse a 64-bit Mach-O header and the load commands that follow it."""
    reader = ByteReader(data)
    header = mach_header_t.read(reader)
    for _ in range(header.ncmds):
        command = load_command_t.read(reader)
        command.data_offset = reader.offset
        body = reader.read(command.cmdsize - load_command_t.SIZE)
        known = LOAD_COMMANDS.get(command.cmd)
        command.data = body if known is None else known.parse(body)
        header.load_commands.append(command)
    return header


@dataclass
class fat_arch(BinaryStruct):
    cputype: u32be
    cpusubtype: u32be
    offset: u32be
    size: u32be
    align: u32be


@dataclass
class fat_header(BinaryStruct, byte_order=">"):
    magic: u32
    nfat_arch: u32
    archs: list[fat_arch] = field(default_factory=list)


def parse_fat_header(data: bytes) -> fat_header:
    """Parse a fat header and its architectures."""
    reader = ByteReader(data)
    header = fat_header.read(reader)
    header.archs = [fat_arch.read(reader) for _ in range(header.nfat_arch)]
    return header


@dataclass
class thread_identifier_info(BinaryStruct):
    thread_id: u64  # system-wide unique 64-bit thread id
    thread_handle: u64  # handle to be used by libproc
    dispatch_qaddr: u64  # libdispatch queue address


THREAD_IDENTIFIER_INFO_COUNT = thread_identifier_info.SIZE / 4


@dataclass
class ipc_info_name_t(BinaryStruct):
    iin_name: mach_port_name_t  # port name, including gen number
    iin_collision: integer_t  # collision at this entry?
    iin_type: mach_port_type_t  # straight port type
    iin_urefs: mach_port_urefs_t  # user-references
    iin_object: natural_t  # object pointer/identifier
    iin_next: natural_t  # marequest/next in free list
    iin_hash: natural_t  # hash index


@dataclass
class ipc_info_port_t(BinaryStruct):
    iip_port_object: natural_t  # port object identifier
    iip_receiver_object: natural_t  # receiver task identifier


POLLIN = 0x01
POLLPRI = 0x02
POLLOUT = 0x04
POLLERR = 0x08
POLLHUP = 0x10
POLLNVAL = 0x20


@dataclass
class pollfd(BinaryStruct):
    fd: i32
    events: i16
    revents: i16
