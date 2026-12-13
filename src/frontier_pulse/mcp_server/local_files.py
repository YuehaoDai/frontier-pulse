"""Read regular local files without following links across the configured roots."""

import ntpath
import os
import re
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import NamedTuple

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
    _create_file = _kernel.CreateFileW
    _create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _create_file.restype = wintypes.HANDLE
    _file_info = _kernel.GetFileInformationByHandleEx
    _file_info.argtypes = (wintypes.HANDLE, wintypes.INT, wintypes.LPVOID, wintypes.DWORD)
    _file_info.restype = wintypes.BOOL
    _close_handle = _kernel.CloseHandle
    _close_handle.argtypes = (wintypes.HANDLE,)
    _close_handle.restype = wintypes.BOOL

    _FILE_LIST_DIRECTORY = 0x0001
    _FILE_READ_ATTRIBUTES = 0x0080
    _SHARE_READ_WRITE_DELETE = 0x0007
    _OPEN_EXISTING = 3
    _OPEN_REPARSE_POINT = 0x00200000
    _BACKUP_SEMANTICS = 0x02000000
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _FILE_ATTRIBUTE_TAG_INFO = 9
    _FILE_FULL_DIRECTORY_INFO = 14
    _ERROR_NO_MORE_FILES = 18

    class _DirectoryInfo(ctypes.Structure):
        _fields_ = (
            ("next_offset", wintypes.ULONG),
            ("file_index", wintypes.ULONG),
            ("times_and_sizes", wintypes.LARGE_INTEGER * 6),
            ("attributes", wintypes.ULONG),
            ("name_length", wintypes.ULONG),
            ("ea_size", wintypes.ULONG),
            ("name", wintypes.WCHAR * 1),
        )


class ReadError(ValueError):
    """A local-data error with a client-safe explanation."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

    def as_dict(self) -> dict:
        return {"code": self.code, "message": str(self)}


class LocalEntry(NamedTuple):
    name: str
    is_directory: bool
    is_link: bool
    is_hidden: bool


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


def _verify_windows_handle(handle: int, path: Path) -> None:
    buffer = ctypes.create_unicode_buffer(32768)
    length = _final_path(handle, buffer, len(buffer), 0)
    if not 0 < length < len(buffer) or Path(buffer.value[4:]) != path:
        raise unsafe_path()


@contextmanager
def _open_directory(path: Path) -> Iterator[int]:
    # Pin each parent with an open descriptor so an atomic replacement cannot
    # redirect a later component lookup to a symlink.
    with ExitStack() as stack:
        directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        for part in path.parts[1:]:
            directory = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            stack.callback(os.close, directory)
        yield directory


def _windows_entries(path: Path) -> list[LocalEntry]:
    handle = _create_file(
        str(path),
        _FILE_LIST_DIRECTORY | _FILE_READ_ATTRIBUTES,
        _SHARE_READ_WRITE_DELETE,
        None,
        _OPEN_EXISTING,
        _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT,
        None,
    )
    if handle == _INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # The directory may have changed since lstat(). Inspect the opened
        # object and enumerate through that same handle.
        attrs_and_tag = (wintypes.DWORD * 2)()
        if not _file_info(
            handle, _FILE_ATTRIBUTE_TAG_INFO, attrs_and_tag, ctypes.sizeof(attrs_and_tag)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        attributes = attrs_and_tag[0]
        if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise unsafe_path()
        if not attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
            raise NotADirectoryError
        _verify_windows_handle(handle, path)

        entries = []
        buffer = ctypes.create_string_buffer(64 * 1024)
        while _file_info(handle, _FILE_FULL_DIRECTORY_INFO, buffer, len(buffer)):
            offset = 0
            while True:
                info = _DirectoryInfo.from_buffer(buffer, offset)
                name = ctypes.wstring_at(
                    ctypes.addressof(buffer) + offset + _DirectoryInfo.name.offset,
                    info.name_length // ctypes.sizeof(wintypes.WCHAR),
                )
                if name not in {".", ".."}:
                    attributes = info.attributes
                    entries.append(
                        LocalEntry(
                            name,
                            bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY),
                            bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                            name.startswith(".") or bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN),
                        )
                    )
                if not info.next_offset:
                    break
                offset += info.next_offset
        if (error := ctypes.get_last_error()) != _ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)
        return entries
    finally:
        _close_handle(handle)


def list_local(root: Path, parts: tuple[str, ...] = ()) -> list[LocalEntry]:
    """Inspect directory entries without looking through links or reparse points."""
    path = checked_path(root, parts)
    if os.name == "nt":
        return _windows_entries(path)
    with _open_directory(path) as directory, os.scandir(directory) as entries:
        return [
            LocalEntry(
                entry.name,
                entry.is_dir(follow_symlinks=False),
                entry.is_symlink(),
                entry.name.startswith("."),
            )
            for entry in entries
        ]


def _open_file(path: Path) -> int:
    if os.name == "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_BINARY)
        # A parent can change between lstat() and open(). Check the opened handle
        # before reading any bytes. The default returned path uses a DOS drive.
        try:
            _verify_windows_handle(msvcrt.get_osfhandle(descriptor), path)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    with _open_directory(path.parent) as directory:
        return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)


def stat_local(root: Path, parts: tuple[str, ...], max_bytes: int) -> tuple[int, int, int, int]:
    try:
        path = checked_path(root, parts)
        status = path.lstat()
        if not stat.S_ISREG(status.st_mode):
            raise unsafe_path()
        if status.st_size > max_bytes:
            raise ReadError("file_too_large", "A local file exceeds the read limit.")
        return (status.st_mtime_ns, status.st_ctime_ns, status.st_size, status.st_ino)
    except FileNotFoundError:
        raise ReadError("file_missing", "A local file is missing.") from None
    except OSError:
        raise ReadError("file_unreadable", "A local file could not be read.") from None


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
