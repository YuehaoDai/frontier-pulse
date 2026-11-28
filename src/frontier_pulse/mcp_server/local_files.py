"""Read regular local files without following links across the configured roots."""

import ntpath
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path

_DRIVE_REMOTE = 4

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _final_path = _kernel.GetFinalPathNameByHandleW
    _final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    _final_path.restype = wintypes.DWORD
    _drive_type = _kernel.GetDriveTypeW
    _drive_type.argtypes = (wintypes.LPCWSTR,)
    _drive_type.restype = wintypes.UINT


class ReadError(ValueError):
    """A local-data error with a client-safe explanation."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

    def as_dict(self) -> dict:
        return {"code": self.code, "message": str(self)}


def unsafe_path() -> ReadError:
    return ReadError("unsafe_path", "Only regular files within the configured local root are read.")


def checked_path(root: Path, parts: tuple[str, ...] = ()) -> Path:
    if any(
        part in {"", ".", ".."} or "/" in part or "\\" in part or ntpath.isreserved(part)
        for part in parts
    ):
        raise unsafe_path()
    path = Path(os.path.abspath(root.joinpath(*parts)))
    if os.name == "nt" and (
        not re.fullmatch(r"[A-Za-z]:", path.drive) or _drive_type(path.anchor) == _DRIVE_REMOTE
    ):
        raise unsafe_path()
    for component in (*reversed(path.parents), path):
        status = component.lstat()
        if stat.S_ISLNK(status.st_mode) or (
            getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise unsafe_path()
    return path


def _open_file(path: Path) -> int:
    if os.name == "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_BINARY)
        # A parent can change between lstat() and open(). Check the opened handle
        # before reading any bytes. The default returned path uses a DOS drive.
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = _final_path(msvcrt.get_osfhandle(descriptor), buffer, len(buffer), 0)
            if not 0 < length < len(buffer) or Path(buffer.value[4:]) != path:
                raise unsafe_path()
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    # Pin each parent with an open descriptor so an atomic replacement cannot
    # redirect a later component lookup to a symlink.
    with ExitStack() as stack:
        directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        for part in path.parts[1:-1]:
            directory = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            stack.callback(os.close, directory)
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)


def read_local(root: Path, parts: tuple[str, ...], max_bytes: int) -> bytes:
    try:
        path = checked_path(root, parts)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise unsafe_path()
        with os.fdopen(_open_file(path), "rb") as stream:
            status = os.fstat(stream.fileno())
            if not stat.S_ISREG(status.st_mode):
                raise unsafe_path()
            if status.st_size > max_bytes or len(data := stream.read(max_bytes + 1)) > max_bytes:
                raise ReadError("file_too_large", "A local file exceeds the read limit.")
            return data
    except FileNotFoundError:
        raise ReadError("file_missing", "A local file is missing.") from None
    except OSError:
        raise ReadError("file_unreadable", "A local file could not be read.") from None
