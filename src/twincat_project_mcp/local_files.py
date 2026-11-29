"""Local regular-file reads shared by entry inspection and project capture."""

import os
import stat
from pathlib import Path, PureWindowsPath
from typing import BinaryIO


class UnsafePath(ValueError):
    """The selected path is outside the supported local filesystem boundary."""


class SourceChanged(ValueError):
    """A file or its identity changed during capture."""


def reserved_component(part: str) -> bool:
    """Apply the same Windows filename restrictions on every supported host."""
    stem = part.partition(".")[0].rstrip(" ").upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}:
        return True
    if len(stem) == 4 and stem[:3] in {"COM", "LPT"} and stem[3] in "0123456789¹²³":
        return True
    return part.endswith((" ", ".")) or any(ord(c) < 32 or c in ':*?"<>|' for c in part)


def local_path(path: Path) -> Path:
    """Validate a launch path before performing filesystem I/O.

    Args:
        path: Operator-selected local file or root.

    Returns:
        A normalized absolute path.

    Raises:
        UnsafePath: The path uses a network, device or alternate stream form.
    """
    win = PureWindowsPath(path)
    if (
        win.drive.startswith("\\\\")
        or (win.drive and not win.root)
        or any(reserved_component(part) for part in win.parts if part not in {win.anchor, ".."})
        or (os.name == "nt" and win.root and not win.drive)
    ):
        raise UnsafePath("invalid_path: select a local filesystem path")
    return Path(os.path.abspath(path))


def checked_stat(path: Path) -> os.stat_result:
    """Stat a single component and refuse symlinks and Windows reparse points."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise UnsafePath("invalid_path: links are unsupported")
    return info


def _open_file(path: Path) -> BinaryIO:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        stream = path.open("rb")
        try:
            final_name = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
            final_name.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
            final_name.restype = wintypes.DWORD
            buf = ctypes.create_unicode_buffer(32768)
            count = final_name(msvcrt.get_osfhandle(stream.fileno()), buf, len(buf), 0)
            if not 0 < count < len(buf) or Path(buf.value.removeprefix("\\\\?\\")) != path:
                raise UnsafePath("invalid_path: opened file differs from the selected local path")
            return stream
        except BaseException:
            stream.close()
            raise

    # Open each directory relative to its parent descriptor. None of these opens follows links.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent_fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:-1]:
            child_fd = os.open(part, flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent_fd)
        return os.fdopen(fd, "rb")
    finally:
        os.close(parent_fd)


def _version(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def read_local(path: Path, limit: int) -> bytes:
    """Read verified bytes from a local regular file.

    Args:
        path: Local path selected or resolved under the project root.
        limit: Remaining budget for this file.

    Returns:
        Original bytes, including any BOM or line endings.

    Raises:
        OSError: The path cannot be read.
        ValueError: The file is unsafe, over budget or changed while being read.
    """
    path = local_path(path)
    for parent in reversed(path.parents):
        checked_stat(parent)
    initial = checked_stat(path)
    if not stat.S_ISREG(initial.st_mode):
        raise UnsafePath("invalid_path: expected a regular file")
    if initial.st_size > limit:
        raise ValueError("limit_exceeded: file size exceeds capture budget")
    with _open_file(path) as stream:
        opened = os.fstat(stream.fileno())
        if _version(initial) != _version(opened):
            raise SourceChanged("source_changed: file replaced during open")
        data = stream.read(initial.st_size + 1)
        finished = os.fstat(stream.fileno())
    if len(data) != initial.st_size or not (
        _version(initial) == _version(finished) == _version(checked_stat(path))
    ):
        raise SourceChanged("source_changed: retry after the save finishes")
    return data
