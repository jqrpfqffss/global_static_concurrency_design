"""A temporary, space-free spelling for an existing ECRA build-alias directory on Windows."""
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import struct
from threading import Lock


class _UnicodeString(ctypes.Structure):
    _fields_ = [('length', wintypes.USHORT), ('capacity', wintypes.USHORT), ('data', wintypes.LPWSTR)]

    @classmethod
    def from_text(cls, text):
        length = len(text.encode('utf-16-le'))
        return cls(length, length + 2, text)


class _ObjectAttributes(ctypes.Structure):
    _fields_ = [('length', wintypes.ULONG), ('root', wintypes.HANDLE),
                ('name', ctypes.POINTER(_UnicodeString)), ('attributes', wintypes.ULONG),
                ('security', wintypes.LPVOID), ('quality', wintypes.LPVOID)]


_lock = Lock()
_leases = {}


def _logon_directory(kernel):
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(wintypes.HANDLE(-1), 8, ctypes.byref(token)):
        return None
    try:
        data = ctypes.create_string_buffer(128)
        size = wintypes.DWORD()
        # TOKEN_STATISTICS.AuthenticationId follows the eight-byte TokenId.
        if not advapi.GetTokenInformation(token, 10, data, len(data), ctypes.byref(size)):
            return None
        low, high = struct.unpack_from('<II', data.raw, 8)
        # Built-in service identities do not own an interactive user's namespace.
        if high == 0 and low in (0x3e5, 0x3e4, 0x3e7):
            return None
        return rf'\Sessions\0\DosDevices\{high:08x}-{low:08x}'
    finally:
        kernel.CloseHandle(token)


def _retain(parent):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    native = ctypes.WinDLL('ntdll')
    kernel.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.QueryDosDeviceW.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle_type = ctypes.POINTER(wintypes.HANDLE)
    attributes_type = ctypes.POINTER(_ObjectAttributes)
    create = native.NtCreateSymbolicLinkObject
    create.argtypes = [handle_type, wintypes.DWORD, attributes_type, ctypes.POINTER(_UnicodeString)]
    create.restype = wintypes.LONG
    acquire = native.NtOpenSymbolicLinkObject
    acquire.argtypes = [handle_type, wintypes.DWORD, attributes_type]
    acquire.restype = wintypes.LONG
    directory = _logon_directory(kernel)
    if not directory:
        return None
    target = '\\??\\' + str(parent)
    native_target = _UnicodeString.from_text(target)
    candidates = 'ZYXWVUTSRQPONMLKJIHGFED'
    offset = int(hashlib.sha256(target.casefold().encode('utf8')).hexdigest()[:4], 16) % len(candidates)
    ordered = candidates[offset:] + candidates[:offset]
    buffer = ctypes.create_unicode_buffer(32768)

    # Share an existing lease first, including when a more-preferred letter has
    # since become free. Create-only can never replace another caller's link.
    for existing in (True, False):
        for letter in ordered:
            drive = letter + ':'
            found = kernel.QueryDosDeviceW(drive, buffer, len(buffer))
            if existing:
                if not found or buffer.value.casefold() != target.casefold():
                    continue
            elif found or ctypes.get_last_error() != 2:
                continue
            name = _UnicodeString.from_text(directory + '\\' + drive)
            attributes = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), None, ctypes.pointer(name), 0x40, None, None)
            handle = wintypes.HANDLE()
            if existing:
                status = acquire(ctypes.byref(handle), 1, ctypes.byref(attributes))
            else:
                # No permanent flag, open-if, broadcast, registry edit or removal operation.
                status = create(ctypes.byref(handle), 1, ctypes.byref(attributes), ctypes.byref(native_target))
                if (status & 0xffffffff) == 0xc0000035 and kernel.QueryDosDeviceW(drive, buffer, len(buffer)) and buffer.value.casefold() == target.casefold():
                    status = acquire(ctypes.byref(handle), 1, ctypes.byref(attributes))
            if status:
                continue
            path = Path(drive + '\\')
            try:
                if kernel.QueryDosDeviceW(drive, buffer, len(buffer)) and buffer.value.casefold() == target.casefold() and path.samefile(parent):
                    return path, handle
            except OSError:
                pass
            kernel.CloseHandle(handle)
    return None


def retained_spelling(parent):
    """The kernel releases the local name when the last participating process exits, even after a crash."""
    parent = Path(parent).resolve(strict=True)
    if os.name != 'nt':
        return parent
    with _lock:
        if parent not in _leases:
            try:
                lease = _retain(parent)
            except (AttributeError, OSError):
                lease = None
            if lease is None:
                return parent
            _leases[parent] = lease
        return _leases[parent][0]
