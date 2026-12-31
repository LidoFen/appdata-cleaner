"""Move one file or folder to the Windows Recycle Bin, or refuse.

Windows normally deletes an item for good when it cannot be recycled (too big
for the bin, bin turned off, drive without a bin). To never do that behind the
user's back, this uses IFileOperation with a progress sink: just before each
delete Windows tells the sink whether the item will really be recycled, and
the sink cancels the operation when it will not.

Plain ctypes, so there is nothing extra to install. Safe to import anywhere;
recycle() only works on Windows.
"""

import ctypes
import os
import sys


class NotRecyclable(OSError):
    """Windows would have deleted the item for good; it was left untouched."""


class InUse(OSError):
    """A running app has the item open, or Windows denied access to it."""


# sharing violation, lock violation, access denied, needs administrator:
# plain Windows codes, then the copy engine's own (COPYENGINE_E_*, sherrors.h)
_IN_USE_CODES = {0x80070020, 0x80070021, 0x80070005,
                 0x80270002, 0x80270021, 0x80270022, 0x80270027, 0x80270028}

_FLAGS = (
    0x0004 | 0x0010 | 0x0200 | 0x0400  # FOF_NO_UI: silent, no prompts, no error boxes
    | 0x00080000  # FOFX_RECYCLEONDELETE
    | 0x20000000  # FOFX_ADDUNDORECORD
)
_TSF_DELETE_RECYCLE_IF_POSSIBLE = 0x80
_S_OK = 0
_E_ABORT = -2147467260  # 0x80004004
_E_NOINTERFACE = -2147467262  # 0x80004002
_E_POINTER = -2147467261  # 0x80004003
_RPC_E_CHANGED_MODE = -2147417850  # COM already started in another mode: fine

_HR = ctypes.c_long  # not ctypes.HRESULT: that raises instead of returning
_P = ctypes.c_void_p
_U = ctypes.c_uint32


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]


def _guid(text):
    import uuid
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_FileOperation = _guid("3ad05575-8857-4850-9277-11b85bdb8e09")
_IID_IFileOperation = _guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
_IID_IShellItem = _guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")
_IID_IUnknown = _guid("00000000-0000-0000-c000-000000000046")
_IID_Sink = _guid("04b0f1a7-9490-44bc-96e1-4296a31252e2")

# IFileOperationProgressSink after IUnknown, in vtable order: argument types.
_SINK_METHODS = (
    ("StartOperations", ()),
    ("FinishOperations", (_HR,)),
    ("PreRenameItem", (_U, _P, _P)),
    ("PostRenameItem", (_U, _P, _P, _HR, _P)),
    ("PreMoveItem", (_U, _P, _P, _P)),
    ("PostMoveItem", (_U, _P, _P, _P, _HR, _P)),
    ("PreCopyItem", (_U, _P, _P, _P)),
    ("PostCopyItem", (_U, _P, _P, _P, _HR, _P)),
    ("PreDeleteItem", (_U, _P)),
    ("PostDeleteItem", (_U, _P, _HR, _P)),
    ("PreNewItem", (_U, _P, _P)),
    ("PostNewItem", (_U, _P, _P, _P, _U, _HR, _P)),
    ("UpdateProgress", (ctypes.c_uint, ctypes.c_uint)),
    ("ResetTimer", ()),
    ("PauseTimer", ()),
    ("ResumeTimer", ()),
)


class _Sink:
    """A COM object made of ctypes callbacks. Must outlive the operation."""

    def __init__(self):
        self.refused = False
        self.error = _S_OK
        functype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        known = {bytes(_IID_IUnknown), bytes(_IID_Sink)}

        def query_interface(this, iid, out):
            if not out:
                return _E_POINTER
            ok = bool(iid) and ctypes.string_at(iid, 16) in known
            ctypes.cast(out, ctypes.POINTER(_P))[0] = this if ok else None
            return _S_OK if ok else _E_NOINTERFACE

        # Python owns the memory, so reference counts do not matter.
        methods = [functype(_HR, _P, _P, _P)(query_interface),
                   functype(ctypes.c_ulong, _P)(lambda this: 1),
                   functype(ctypes.c_ulong, _P)(lambda this: 1)]
        for name, args in _SINK_METHODS:
            handler = getattr(self, "_" + name, None) or (lambda this, *a: _S_OK)
            methods.append(functype(_HR, _P, *args)(handler))
        self._methods = methods
        self._vtable = (_P * len(methods))(*[ctypes.cast(m, _P) for m in methods])
        self._object = _P(ctypes.addressof(self._vtable))
        self.pointer = _P(ctypes.addressof(self._object))

    def _PreDeleteItem(self, this, flags, item):
        if flags & _TSF_DELETE_RECYCLE_IF_POSSIBLE:
            return _S_OK
        self.refused = True
        return _E_ABORT

    def _PostDeleteItem(self, this, flags, item, result, created):
        if result < 0:
            self.error = result
        return _S_OK


def _call(obj, index, argtypes, *args):
    """Call method number index of a COM object."""
    vtable = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(_P))[0], ctypes.POINTER(_P))
    return ctypes.WINFUNCTYPE(_HR, _P, *argtypes)(vtable[index])(obj, *args)


def _check(hr, what):
    if hr < 0:
        if hr & 0xFFFFFFFF in _IN_USE_CODES:
            raise InUse("Some files are in use or protected")
        raise OSError(f"{what} (Windows error {hr & 0xFFFFFFFF:#010x})")


def recycle(path):
    """Send path to the Recycle Bin.

    Raises NotRecyclable, leaving the item alone, if Windows cannot recycle
    it, and OSError for anything else that goes wrong.
    """
    if sys.platform != "win32":
        raise OSError("The Recycle Bin is only available on Windows")
    ole32, shell32 = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    ole32.CoInitializeEx.argtypes, ole32.CoInitializeEx.restype = [_P, _U], _HR
    ole32.CoUninitialize.argtypes, ole32.CoUninitialize.restype = [], None
    ole32.CoCreateInstance.argtypes = [_P, _P, _U, _P, _P]
    ole32.CoCreateInstance.restype = _HR
    shell32.SHCreateItemFromParsingName.argtypes = [ctypes.c_wchar_p, _P, _P, _P]
    shell32.SHCreateItemFromParsingName.restype = _HR

    started = ole32.CoInitializeEx(None, 0x2 | 0x4)  # apartment threaded, no OLE1
    if started < 0 and started != _RPC_E_CHANGED_MODE:
        _check(started, "Windows could not start the Recycle Bin")
    operation, item = _P(), _P()
    try:
        _check(ole32.CoCreateInstance(ctypes.byref(_CLSID_FileOperation), None, 0x17,
                                      ctypes.byref(_IID_IFileOperation), ctypes.byref(operation)),
               "Windows could not start the Recycle Bin")
        _check(_call(operation, 5, (_U,), _FLAGS), "Windows could not set up the Recycle Bin")
        _check(shell32.SHCreateItemFromParsingName(os.path.abspath(path), None,
                                                   ctypes.byref(_IID_IShellItem), ctypes.byref(item)),
               "Windows could not open it for recycling; its path may be too long")
        sink = _Sink()
        _check(_call(operation, 18, (_P, _P), item, sink.pointer), "Windows could not recycle it")
        result = _call(operation, 21, ())
        if sink.refused:
            raise NotRecyclable("Too big for the Recycle Bin, or the bin is turned off")
        _check(sink.error, "Windows could not recycle it")
        aborted = ctypes.c_int(0)
        _call(operation, 22, (_P,), ctypes.byref(aborted))
        _check(result, "Windows could not recycle it")
        if aborted.value:
            raise InUse("Some files are in use or protected")
    finally:
        for obj in (item, operation):
            if obj:
                _call(obj, 2, ())
        if started >= 0:
            ole32.CoUninitialize()
