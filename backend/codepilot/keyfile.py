"""Optional, per-user Windows DPAPI storage. Never fall back to a plaintext file."""

import ctypes
import os
import tempfile
from pathlib import Path


def _protect(data: bytes, purpose: bytes, *, decrypt: bool = False) -> bytes:
    from ctypes import wintypes as win

    class Blob(ctypes.Structure):
        _fields_ = [("size", win.DWORD), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob_ptr = ctypes.POINTER(Blob)
    fn.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p, ctypes.c_void_p, win.DWORD, blob_ptr]
    fn.restype = win.BOOL
    src, salt = ctypes.create_string_buffer(data), ctypes.create_string_buffer(purpose)
    incoming = Blob(len(data), ctypes.addressof(src))
    entropy = Blob(len(purpose), ctypes.addressof(salt))
    result = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, default scope is the current Windows user.
    if not fn(incoming, None, entropy, None, None, 1, result):
        raise OSError("Windows key protection failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        kernel.LocalFree(result.data)


class KeyFile:
    available = os.name == "nt"

    def __init__(self, database: Path, provider: str):
        self.path = database.with_name(f".{database.name}.{provider}.dpapi")
        self.purpose = f"CodePilot/{database.name}/{provider}".encode()

    def read(self) -> str | None:
        try:
            with self.path.open("rb") as stream:
                data = stream.read(8193)
        except FileNotFoundError:
            return None
        if not 0 < len(data) <= 8192:
            raise OSError("Invalid credential file")
        try:
            return _protect(data, self.purpose, decrypt=True).decode("ascii")
        except UnicodeError as exc:
            raise OSError("Invalid credential") from exc

    def write(self, key: str):
        encrypted = _protect(key.encode("ascii"), self.purpose)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(encrypted)
                stream.close()
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)

    def clear(self):
        self.path.unlink(missing_ok=True)
