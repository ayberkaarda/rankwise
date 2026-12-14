"""Take away from this process everything that computing does not need.

A seccomp filter lets through a short list of system calls: using memory, reading and writing what
is already open, the clock, and ending. The kernel answers all others with "operation not
permitted". So there is no way to open a socket or a file, to start a program, or to signal or
inspect another process, whatever code runs here later. The filter cannot be removed.

Any process may do this to itself, so it also works in a container without capabilities. It needs a
kernel with seccomp, which is every Linux that runs containers. Landlock could restrict files by
path, but is missing from many kernels, and older ones do not restrict signals or sockets with it.
"""

import ctypes
import os
import platform
import struct
import sys
from dataclasses import dataclass

# The numbers on x86-64 and on 64-bit ARM, which has `ppoll` only.
_ALLOWED: dict[str, tuple[int, int]] = {
    "read": (0, 63),
    "write": (1, 64),
    "readv": (19, 65),
    "writev": (20, 66),
    "close": (3, 57),
    "fstat": (5, 80),
    "lseek": (8, 62),
    "poll": (7, 73),
    "ppoll": (271, 73),
    "mmap": (9, 222),
    "mprotect": (10, 226),
    "munmap": (11, 215),
    "mremap": (25, 216),
    "madvise": (28, 233),
    "brk": (12, 214),
    "futex": (202, 98),
    "set_robust_list": (273, 99),
    "rseq": (334, 293),
    "membarrier": (324, 283),
    "sched_yield": (24, 124),
    "sched_getaffinity": (204, 123),
    "restart_syscall": (219, 128),
    "rt_sigaction": (13, 134),
    "rt_sigprocmask": (14, 135),
    "rt_sigreturn": (15, 139),
    "sigaltstack": (131, 132),
    "clock_gettime": (228, 113),
    "clock_getres": (229, 114),
    "clock_nanosleep": (230, 115),
    "nanosleep": (35, 101),
    "gettimeofday": (96, 169),
    "getrandom": (318, 278),
    "getpid": (39, 172),
    "gettid": (186, 178),
    "getrusage": (98, 165),
    "sysinfo": (99, 179),
    "exit": (60, 93),
    "exit_group": (231, 94),
}


@dataclass(frozen=True, slots=True)
class _Architecture:
    # From linux/audit.h. The filter checks it before it trusts the number of a call.
    audit_number: int
    # Of the call `seccomp` itself.
    seccomp: int
    allowed: frozenset[int]


_ARCHITECTURES = {
    "x86_64": _Architecture(0xC000003E, 317, frozenset(x86 for x86, _ in _ALLOWED.values())),
    "aarch64": _Architecture(0xC00000B7, 277, frozenset(arm for _, arm in _ALLOWED.values())),
}

_PR_SET_NO_NEW_PRIVS = 38
_SECCOMP_SET_MODE_FILTER = 1
_SECCOMP_FILTER_FLAG_TSYNC = 1

# Classic BPF, see linux/filter.h: load a word, compare and jump, return.
_LOAD = 0x20
_JUMP_IF_EQUAL = 0x15
_RETURN = 0x06
_ALLOW = 0x7FFF0000
_REFUSE = 0x00050000 | 1  # EPERM
_KILL = 0x80000000


class SandboxError(Exception):
    """The process could not be restricted, so it must not touch untrusted input."""


class _Program(ctypes.Structure):
    _fields_ = (("length", ctypes.c_ushort), ("instructions", ctypes.c_char_p))


def _filter(architecture: _Architecture) -> bytes:
    def instruction(code: int, value: int, if_true: int = 0, if_false: int = 0) -> bytes:
        return struct.pack("=HBBI", code, if_true, if_false, value)

    numbers = sorted(architecture.allowed)
    program = [
        # The second word of seccomp_data is the architecture, the first the number of the call.
        instruction(_LOAD, 4),
        instruction(_JUMP_IF_EQUAL, architecture.audit_number, if_true=1),
        instruction(_RETURN, _KILL),
        instruction(_LOAD, 0),
    ]
    program += [
        instruction(_JUMP_IF_EQUAL, number, if_true=len(numbers) - position)
        for position, number in enumerate(numbers)
    ]
    program += [instruction(_RETURN, _REFUSE), instruction(_RETURN, _ALLOW)]
    return b"".join(program)


def restrict_process() -> None:
    """Apply the filter to all threads of this process, or raise `SandboxError`.

    Everything that is imported or opened later fails, so this has to come last. Does nothing on
    systems other than Linux, where the parser process is separated from the worker less strictly.
    """
    if sys.platform == "linux":
        machine = platform.machine()
        architecture = _ARCHITECTURES.get(machine)
        if architecture is None:
            raise SandboxError(f"no list of system calls for {machine}")
        instructions = _filter(architecture)
        program = _Program(len(instructions) // 8, instructions)
        libc = ctypes.CDLL(None, use_errno=True)
        # Without it, only a privileged process may set a filter.
        if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise SandboxError(f"no_new_privs: {os.strerror(ctypes.get_errno())}")
        result = libc.syscall(
            architecture.seccomp,
            _SECCOMP_SET_MODE_FILTER,
            _SECCOMP_FILTER_FLAG_TSYNC,
            ctypes.byref(program),
        )
        if result != 0:
            raise SandboxError(f"seccomp: {os.strerror(ctypes.get_errno())}")
