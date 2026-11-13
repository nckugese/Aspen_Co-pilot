"""stdin for the MCP stdio transport that never leaves a read pending on the pipe.

On Windows, while a thread is blocked reading the stdin pipe, the first load of a DLL that
carries the gfortran runtime (scipy's OpenBLAS and its Fortran extensions) blocks until input
arrives: its startup queries the standard handles. The MCP SDK reads stdin with a blocking
readline, so the first optimize call -- it imports scipy, sklearn, skopt and botorch -- hung
for as long as the client sent nothing. Here stdin is read only when PeekNamedPipe says bytes
are waiting, polling every POLL_S seconds on the event loop.
"""

from __future__ import annotations

import ctypes
import os
import sys

import anyio

POLL_S = 0.01
_FILE_TYPE_PIPE = 3

if sys.platform == "win32":
    import ctypes.wintypes as wt
    import msvcrt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.PeekNamedPipe.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p,
                                   ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    _k32.PeekNamedPipe.restype = wt.BOOL
    _k32.GetFileType.argtypes = [wt.HANDLE]
    _k32.GetFileType.restype = wt.DWORD


class PipeLines:
    """The pipe's lines as str, each with its newline, for ``stdio_server(stdin=...)``; bytes
    that are not UTF-8 are replaced, as the SDK's own reader does, so one bad line is a parse
    error for that message rather than the end of the server."""

    def __init__(self, fd: int):
        self._fd = fd
        self._handle = msvcrt.get_osfhandle(fd)
        self._buf = b""
        self._eof = False

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        while True:
            i = self._buf.find(b"\n")
            if i >= 0:
                line, self._buf = self._buf[:i + 1], self._buf[i + 1:]
                return line.decode("utf-8", errors="replace")
            if self._eof:
                if not self._buf:
                    raise StopAsyncIteration
                line, self._buf = self._buf, b""
                return line.decode("utf-8", errors="replace")
            chunk = self._ready()
            if chunk is None:
                await anyio.sleep(POLL_S)
            elif chunk:
                self._buf += chunk
            else:
                self._eof = True

    def _ready(self) -> bytes | None:
        """The bytes waiting on the pipe; None: none yet; b"": the client closed it."""
        avail = wt.DWORD()
        if not _k32.PeekNamedPipe(self._handle, None, 0, None, ctypes.byref(avail), None):
            return b""
        return os.read(self._fd, avail.value) if avail.value else None


def stdin() -> PipeLines | None:
    """A PipeLines over stdin when it is a pipe on Windows (every MCP client); None otherwise
    (a console, a file), for the SDK's own reader."""
    if sys.platform != "win32":
        return None
    try:
        fd = sys.stdin.fileno()
        handle = msvcrt.get_osfhandle(fd)
    except (AttributeError, OSError, ValueError):
        return None
    return PipeLines(fd) if _k32.GetFileType(handle) == _FILE_TYPE_PIPE else None
