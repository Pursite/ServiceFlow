"""Private filesystem storage with an exact name and descriptor-relative I/O."""

import os
import re
import stat
from contextlib import contextmanager, suppress
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.files.storage import Storage

KEY = re.compile(r"[a-f0-9]{32}\.webp")
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def private_root(location):
    root = Path(location)
    project = settings.BASE_DIR.parent
    tenant = settings.STORAGES.get("tenant_media", {}).get("OPTIONS", {}).get("location")
    forbidden = [
        settings.STATIC_ROOT,
        *settings.STATICFILES_DIRS,
        settings.MEDIA_ROOT,
        tenant,
        project / "frontend",
        "/var/www",
        "/srv/www",
        *settings.TICKET_PUBLIC_ROOTS,
    ]
    try:
        if not root.is_absolute() or root.resolve() != root or root == root.parent:
            raise OSError("Invalid Ticket media root.")
        for path in forbidden:
            if path:
                other = Path(path).resolve()
                if root.is_relative_to(other) or other.is_relative_to(root):
                    raise OSError("Overlapping Ticket media root.")
    except RuntimeError, ValueError:
        raise OSError("Invalid Ticket media root.") from None
    return root


class TicketStorage(Storage):
    def __init__(self, location):
        self.location = location

    @contextmanager
    def directory(self):
        root = private_root(self.location)
        descriptor = os.open(root.anchor, DIRECTORY_FLAGS)
        try:
            for index, part in enumerate(root.parts[1:], start=1):
                # Walk every component without following links, including after validation.
                if index == len(root.parts) - 1 and not settings.PRODUCTION:
                    with suppress(FileExistsError):
                        os.mkdir(part, mode=0o700, dir_fd=descriptor)
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            info = os.fstat(descriptor)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise OSError("Unsafe Ticket media directory permissions.")
            yield descriptor
        finally:
            os.close(descriptor)

    def write(self, name, data):
        self.validate_key(name)
        with self.directory() as directory:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)

    def _open(self, name, mode="rb"):
        self.validate_key(name)
        if mode != "rb":
            raise ValueError("Ticket files are read-only.")
        with self.directory() as directory:
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
                os.close(descriptor)
                raise OSError("Unsafe Ticket media file.")
            return File(os.fdopen(descriptor, "rb"))

    def delete(self, name):
        self.validate_key(name)
        with self.directory() as directory:
            with suppress(FileNotFoundError):
                os.unlink(name, dir_fd=directory)
            os.fsync(directory)

    @staticmethod
    def validate_key(name):
        if not KEY.fullmatch(name):
            raise OSError("Invalid Ticket media key.")
