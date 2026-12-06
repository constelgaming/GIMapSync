"""Pick the graphics chip the map page draws with.

On laptops with two chips (e.g. Intel + NVIDIA), drawing the map page on the NVIDIA chip
made the map flash black (unpainted tiles) while dragging and zooming; on the built-in
chip it never did (measured on screen, many runs). Windows can send pythonw.exe to the
NVIDIA chip ("High performance" in Windows graphics settings). So before Qt starts, pick
the built-in (low-power) chip for the page: the one with the least dedicated video memory.
This also leaves the NVIDIA chip to the game. QT_D3D_ADAPTER_INDEX set by hand wins."""

import ctypes
import logging
import os
from ctypes import wintypes

log = logging.getLogger("gimapsync")

SOFTWARE_VENDOR = 0x1414  # "Microsoft Basic Render Driver": not a real chip


class _GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]


class _AdapterDesc(ctypes.Structure):  # DXGI_ADAPTER_DESC
    _fields_ = [("Description", wintypes.WCHAR * 128), ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", ctypes.c_int64)]


_IID_FACTORY1 = _GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))


def _call(obj, index, *args, restype=ctypes.HRESULT):
    """Call method `index` of the COM object `obj` (a void pointer)."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    types = [type(a) if isinstance(a, ctypes._SimpleCData) else ctypes.c_void_p for a in args]  # byref -> pointer
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *types)(vtable[index])
    return fn(obj, *args)


def adapters():
    """[(index, name, vendor id, dedicated video memory)] in the order Qt numbers them
    (this process's order, which follows the Windows graphics preference)."""
    factory = ctypes.c_void_p()
    ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory))
    found = []
    try:
        i = 0
        while True:
            adapter = ctypes.c_void_p()
            if _call(factory, 7, wintypes.UINT(i), ctypes.byref(adapter), restype=ctypes.c_long) != 0:
                break  # EnumAdapters: no more
            desc = _AdapterDesc()
            _call(adapter, 8, ctypes.byref(desc))  # GetDesc
            found.append((i, desc.Description, desc.VendorId, desc.DedicatedVideoMemory))
            _call(adapter, 2, restype=wintypes.ULONG)  # Release
            i += 1
    finally:
        _call(factory, 2, restype=wintypes.ULONG)
    return found


def choose_adapter():
    if os.environ.get("QT_D3D_ADAPTER_INDEX"):
        log.info("Graphics chip set by hand: QT_D3D_ADAPTER_INDEX=%s", os.environ["QT_D3D_ADAPTER_INDEX"])
        return
    try:
        chips = [a for a in adapters() if a[2] != SOFTWARE_VENDOR]
    except OSError:
        log.warning("Could not list graphics chips", exc_info=True)
        return
    if len(chips) < 2:
        return  # one chip: nothing to choose
    index, name, _vendor, _mem = min(chips, key=lambda a: a[3])
    os.environ["QT_D3D_ADAPTER_INDEX"] = str(index)
    log.info("Map drawn with the built-in graphics chip %d (%s); chips: %s",
             index, name, ", ".join(f"{a[0]} {a[1]}" for a in chips))
