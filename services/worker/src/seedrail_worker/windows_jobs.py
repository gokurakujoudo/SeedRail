"""Keep each process in a Windows job from its first instruction (Windows 10 x64)."""

import ctypes as c
import os
from pathlib import Path
from subprocess import list2cmdline

kernel = c.WinDLL("kernel32", use_last_error=True)
for function in (kernel.CreateJobObjectW, kernel.OpenJobObjectW):
    function.restype = c.c_void_p


def check_call(success: int) -> None:
    """Translate a failed Win32 call immediately.

    :param success: Nonzero on success.
    :returns: None.
    :raises OSError: Windows rejected the operation.
    """
    if not success:
        error = c.WinError(c.get_last_error())
        error.add_note("Windows could not complete a SeedRail process or job operation.")
        raise error


class StartupInfoEx(c.Structure):
    """Lay out STARTUPINFOEXW, retaining the leading unused display fields."""

    _fields_ = [
        ("size", c.c_ulong),
        ("unused", c.c_byte * 56),
        ("flags", c.c_ulong),
        ("reserved", c.c_void_p * 2),
        ("stdin", c.c_void_p),
        ("stdout", c.c_void_p),
        ("stderr", c.c_void_p),
        ("attributes", c.c_void_p),
    ]


class ProcessInfo(c.Structure):
    """Keep the kernel handle so PID reuse cannot redirect a query."""

    _fields_ = [
        ("handle", c.c_void_p),
        ("thread", c.c_void_p),
        ("pid", c.c_ulong),
        ("tid", c.c_ulong),
    ]

    def read_exit(self) -> int | None:
        """Read a signaled process, including a real exit code of 259.

        :returns: Unsigned exit status or None while active.
        :raises OSError: Windows cannot read the process.
        """
        handle = c.c_void_p(self.handle)
        if kernel.WaitForSingleObject(handle, 0) == 258:
            return None
        code = c.c_ulong()
        check_call(kernel.GetExitCodeProcess(handle, c.byref(code)))
        return code.value

    def close_handle(self) -> None:
        """Release the original process handle.

        :returns: None.
        """
        kernel.CloseHandle(c.c_void_p(self.handle))


def count_members(handle: c.c_void_p) -> int:
    """Read ActiveProcesses from JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.

    :param handle: Live job handle.
    :returns: Number of active members including descendants.
    :raises OSError: The kernel could not supply accounting data.
    """
    stats = (c.c_ulong * 12)()
    check_call(kernel.QueryInformationJobObject(handle, 1, stats, c.sizeof(stats), None))
    return stats[10]


def check_empty(name: str) -> bool:
    """Verify that a prior owner left no active job members.

    :param name: Unique job identity from the durable reservation.
    :returns: True when the job is gone or empty.
    :raises OSError: The job exists but cannot be inspected.
    """
    handle = c.c_void_p(kernel.OpenJobObjectW(4, False, name))
    if not handle and c.get_last_error() == 2:
        return True
    check_call(bool(handle))
    try:
        return not count_members(handle)
    finally:
        kernel.CloseHandle(handle)


class ProcessJob:
    """Own a single non-inheritable kill-on-close job handle."""

    def __init__(self, name: str) -> None:
        """Establish cleanup before any associated command can start.

        :param name: Random per-execution job name.
        :returns: None.
        :raises FileExistsError: Another process already owns this job.
        :raises OSError: Job creation or cleanup configuration failed.
        """
        self.name = name
        self.handle = c.c_void_p(kernel.CreateJobObjectW(None, name))
        check_call(bool(self.handle))
        # Extended limit information on x64. LimitFlags follows two LARGE_INTEGERs.
        limits = (c.c_ulong * 36)()
        limits[4] = 0x2000
        try:
            if c.get_last_error() == 183:
                raise FileExistsError(f"Job {name} already has an owner.")
            check_call(kernel.SetInformationJobObject(self.handle, 9, limits, c.sizeof(limits)))
        except OSError:
            self.close_handle()
            raise

    def count_processes(self) -> int:
        """Inspect the full tree even after the root has exited.

        :returns: Count of active members.
        :raises OSError: The operating system could not inspect the job.
        """
        return count_members(self.handle)

    def stop_processes(self) -> None:
        """Request termination of every remaining member.

        :returns: None. The caller must still verify the active count.
        :raises OSError: Windows rejected the stop request.
        """
        check_call(kernel.TerminateJobObject(self.handle, 1))

    def close_handle(self) -> None:
        """Close the owner handle and terminate remaining members.

        :returns: None.
        """
        kernel.CloseHandle(self.handle)

    def start_process(
        self, argv: tuple[str, ...], cwd: Path, env: dict[str, str], streams: tuple[int, ...] = ()
    ) -> ProcessInfo:
        """Start with atomic job assignment and an explicit inheritance list.

        :param argv: Literal command arguments, including the program.
        :param cwd: Business or Wrapper working directory.
        :param env: Complete child environment.
        :param streams: Optional native stdin, stdout and stderr handles.
        :returns: Owned process handle and identifier.
        :raises OSError: Windows could not assign or start the command.
        """
        startup = StartupInfoEx()
        startup.size = c.sizeof(startup)
        count = 1 + bool(streams)
        size = c.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, count, 0, c.byref(size))
        storage = c.create_string_buffer(size.value)
        startup.attributes = c.addressof(storage)
        attrs = c.c_void_p(startup.attributes)
        check_call(kernel.InitializeProcThreadAttributeList(attrs, count, 0, c.byref(size)))
        try:
            check_call(
                kernel.UpdateProcThreadAttribute(
                    attrs, 0, 0x2000D, c.byref(self.handle), c.sizeof(self.handle), None, None
                )
            )
            if streams:
                startup.flags = 0x100
                startup.stdin, startup.stdout, startup.stderr = streams
                handles = (c.c_void_p * 3)(*streams)
                check_call(
                    kernel.UpdateProcThreadAttribute(
                        attrs, 0, 0x20002, handles, c.sizeof(handles), None, None
                    )
                )
            info = ProcessInfo()
            block = "".join(
                f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda item: item[0].upper())
            )
            line = c.create_unicode_buffer(list2cmdline(argv))
            # Extended startup information, Unicode environment and no console.
            check_call(
                kernel.CreateProcessW(
                    None,
                    line,
                    None,
                    None,
                    bool(streams),
                    0x08080400,
                    c.create_unicode_buffer(block),
                    os.fspath(cwd),
                    c.byref(startup),
                    c.byref(info),
                )
            )
            kernel.CloseHandle(c.c_void_p(info.thread))
            return info
        finally:
            kernel.DeleteProcThreadAttributeList(attrs)
