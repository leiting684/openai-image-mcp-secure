"""Open local images beneath approved directories without following directory links."""

import os
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .policy import PolicyError, directory

if os.name == "nt":
    from ctypes import WinDLL, wintypes

    _get_drive_type = WinDLL("kernel32").GetDriveTypeW
    _get_drive_type.argtypes = (wintypes.LPCWSTR,)
    _get_drive_type.restype = wintypes.UINT
    DRIVE_UNKNOWN, DRIVE_NO_ROOT_DIR, DRIVE_REMOTE = 0, 1, 4


def reserved(part):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return Path(part).is_reserved() or part.endswith((".", " ")) or any(c in ':*?"<>|' or ord(c) < 32 for c in part)


def local_path(path: Path) -> Path:
    if (not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\\\", "//"))
            or any(os.name == "nt" and reserved(part) for part in path.parts[1:])):
        raise PolicyError("Use a full local path inside an approved image directory.")
    if os.name == "nt":
        drive_type = _get_drive_type(path.anchor)
        if drive_type == DRIVE_REMOTE:
            raise PolicyError("Mapped network drives are not allowed for images.")
        if drive_type in (DRIVE_UNKNOWN, DRIVE_NO_ROOT_DIR):
            raise PolicyError("The image drive is missing or its type is unknown.")
    return path


@contextmanager
def locked_directory(folder: Path, *, create: bool = False):
    """Pin each component during I/O. Never traverse a junction or symbolic link."""
    # An input file may sit directly in a drive root or home directory.
    # Creating output still requires a dedicated directory.
    folder = local_path(directory(str(folder)) if create else folder)
    current = Path(folder.anchor)
    with ExitStack() as stack:
        if os.name == "nt":
            import win32con
            import win32file
            import pywintypes

            for part in folder.parts[1:]:
                current /= part
                try:
                    if create:
                        current.mkdir(exist_ok=True)
                    handle = win32file.CreateFile(
                        str(current), 0x80,  # FILE_READ_ATTRIBUTES
                        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE, None,
                        win32con.OPEN_EXISTING, win32con.FILE_FLAG_BACKUP_SEMANTICS |
                        win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
                    stack.callback(handle.Close)
                    attrs = win32file.GetFileInformationByHandle(handle)[0]
                    if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or not attrs & stat.FILE_ATTRIBUTE_DIRECTORY:
                        raise PolicyError("Linked or non-directory image folders are denied.")
                except pywintypes.error:
                    raise PolicyError("Image directory is missing or inaccessible.") from None
            yield None
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(current, flags)
            stack.callback(os.close, fd)
            for part in folder.parts[1:]:
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                fd = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, fd)
            yield fd


@contextmanager
def source_file(path: Path, roots: tuple[Path, ...] | None):
    """None permits any local parent, while an empty allowlist permits none."""
    path = local_path(path)
    if roots is not None:
        roots = tuple(local_path(directory(str(root))) for root in roots)
        if not any(path.parts[:len(root.parts)] == root.parts for root in roots):
            raise PolicyError("Image path is outside the allowed directories.")
        if path in roots:
            raise PolicyError("The supplied path isn't a file.")
    with locked_directory(path.parent) as directory_fd:
        if os.name == "nt":
            import msvcrt
            import win32con
            import win32file
            import pywintypes

            try:
                handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                              None, win32con.OPEN_EXISTING,
                                              win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
            except pywintypes.error:
                raise PolicyError("The supplied path isn't a file or is inaccessible.") from None
            try:
                info = win32file.GetFileInformationByHandle(handle)
                if info[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT or info[7] != 1:
                    raise PolicyError("Linked images are denied.")
                fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
                handle.Detach()
            finally:
                handle.Close()
        else:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise PolicyError("The supplied path isn't a file or is linked.")
            yield stream


def write_new(path: Path, data: bytes, directory_fd) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    name = path if directory_fd is None else path.name
    fd = os.open(name, flags, mode=0o600, dir_fd=directory_fd)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
