"""Minimal DirectShow video capture on comtypes only (no numpy, no OpenCV).

Adapted from the MIT-licensed pygrabber project (c) 2019 Andrea Schiavinato, trimmed to what a
QR scanner needs: list video input devices, open one, and receive raw RGB24 frames.
"""
from ctypes import POINTER, Structure, c_int, c_long, c_longlong, c_short, c_uint32, cast
from ctypes.wintypes import DWORD, RECT

from comtypes import COMMETHOD, GUID, HRESULT, COMObject, IPersist, IUnknown, c_ulong, client
from comtypes.persist import IPropertyBag

qedit = client.GetModule("qedit.dll")
quartz = client.GetModule("quartz.dll")

CLSID_FilterGraph = "{E436EBB3-524F-11CE-9F53-0020AF0BA770}"
CLSID_SampleGrabber = "{C1F400A0-3F08-11d3-9F0B-006008039E37}"
CLSID_NullRender = "{C1F400A4-3F08-11D3-9F0B-006008039E37}"
CLSID_SystemDeviceEnum = "{62BE5D10-60EB-11d0-BD3B-00A0C911CE86}"
CLSID_VideoInputDeviceCategory = "{860bb310-5d01-11d0-bd3b-00a0c911ce86}"
MEDIATYPE_Video = "{73646976-0000-0010-8000-00AA00389B71}"
MEDIASUBTYPE_RGB24 = "{E436EB7D-524F-11CE-9F53-0020AF0BA770}"


class BITMAPINFOHEADER(Structure):
    _fields_ = [("biSize", c_uint32), ("biWidth", c_int), ("biHeight", c_int), ("biPlanes", c_short),
                ("biBitCount", c_short), ("biCompression", c_uint32), ("biSizeImage", c_uint32),
                ("biXPelsPerMeter", c_long), ("biYPelsPerMeter", c_long), ("biClrUsed", c_uint32),
                ("biClrImportant", c_uint32)]


class VIDEOINFOHEADER(Structure):
    _fields_ = (("source", RECT), ("target", RECT), ("bit_rate", DWORD), ("bit_error_rate", DWORD),
                ("avg_time_per_frame", c_longlong), ("bmi_header", BITMAPINFOHEADER))


class IPersistStream(IPersist):
    _case_insensitive_ = True
    _iid_ = GUID("{00000109-0000-0000-C000-000000000046}")
    _idlflags_ = []


class ISequentialStream(IUnknown):
    _case_insensitive_ = True
    _iid_ = GUID("{0C733A30-2A1C-11CE-ADE5-00AA0044773D}")
    _idlflags_ = []


class IStream(ISequentialStream):
    _case_insensitive_ = True
    _iid_ = GUID("{0000000C-0000-0000-C000-000000000046}")
    _idlflags_ = []


class IEnumMoniker(IUnknown):
    _case_insensitive_ = True
    _iid_ = GUID("{00000102-0000-0000-C000-000000000046}")
    _idlflags_ = []


class IMoniker(IPersistStream):
    _case_insensitive_ = True
    _iid_ = GUID("{0000000F-0000-0000-C000-000000000046}")
    _idlflags_ = []


class IBindCtx(IUnknown):
    _case_insensitive_ = True
    _iid_ = GUID("{0000000E-0000-0000-C000-000000000046}")
    _idlflags_ = []


class _ULARGE(Structure):
    _fields_ = [("QuadPart", c_longlong)]


IPersistStream._methods_ = [
    COMMETHOD([], HRESULT, "IsDirty"),
    COMMETHOD([], HRESULT, "Load", (["in"], POINTER(IStream), "pstm")),
    COMMETHOD([], HRESULT, "Save", (["in"], POINTER(IStream), "pstm"), (["in"], c_int, "fClearDirty")),
    COMMETHOD([], HRESULT, "GetSizeMax", (["out"], POINTER(_ULARGE), "pcbSize")),
]
IEnumMoniker._methods_ = [
    COMMETHOD([], HRESULT, "Next", (["in"], c_ulong, "celt"),
              (["out"], POINTER(POINTER(IMoniker)), "rgelt"), (["out"], POINTER(c_ulong), "pceltFetched")),
    COMMETHOD([], HRESULT, "Skip", (["in"], c_ulong, "celt")),
    COMMETHOD([], HRESULT, "Reset"),
    COMMETHOD([], HRESULT, "Clone", (["out"], POINTER(POINTER(IEnumMoniker)), "ppenum")),
]
IMoniker._methods_ = [
    COMMETHOD([], HRESULT, "BindToObject", (["in"], POINTER(IBindCtx), "pbc"),
              (["in"], POINTER(IMoniker), "pmkToLeft"), (["in"], POINTER(GUID), "riidResult"),
              (["out"], POINTER(POINTER(IUnknown)), "ppvResult")),
    COMMETHOD([], HRESULT, "BindToStorage", (["in"], POINTER(IBindCtx), "pbc"),
              (["in"], POINTER(IMoniker), "pmkToLeft"), (["in"], POINTER(GUID), "riid"),
              (["out"], POINTER(POINTER(IUnknown)), "ppvObj")),
]


class ICreateDevEnum(IUnknown):
    _case_insensitive_ = True
    _iid_ = GUID("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
    _idlflags_ = []


ICreateDevEnum._methods_ = [
    COMMETHOD([], HRESULT, "CreateClassEnumerator", (["in"], POINTER(GUID), "clsidDeviceClass"),
              (["out"], POINTER(POINTER(IEnumMoniker)), "ppEnumMoniker"), (["in"], c_int, "dwFlags")),
]


class ISampleGrabber(IUnknown):
    _case_insensitive_ = True
    _iid_ = GUID("{6B652FFF-11FE-4FCE-92AD-0266B5D7C78F}")
    _idlflags_ = []


ISampleGrabber._methods_ = [
    COMMETHOD([], HRESULT, "SetOneShot", ([], c_int, "OneShot")),
    COMMETHOD([], HRESULT, "SetMediaType", ([], POINTER(qedit._AMMediaType), "pType")),
    COMMETHOD([], HRESULT, "GetConnectedMediaType", (["out"], POINTER(qedit._AMMediaType), "pType")),
    COMMETHOD([], HRESULT, "SetBufferSamples", ([], c_int, "BufferThem")),
    COMMETHOD([], HRESULT, "GetCurrentBuffer", (["in", "out"], POINTER(c_int), "pBufferSize"),
              (["out"], POINTER(c_int), "pBuffer")),
    COMMETHOD([], HRESULT, "GetCurrentSample",
              (["out", "retval"], POINTER(POINTER(qedit.IMediaSample)), "ppSample")),
    COMMETHOD([], HRESULT, "SetCallback", ([], POINTER(qedit.ISampleGrabberCB), "pCallback"),
              ([], c_int, "WhichMethodToCallback")),
]


def _enum_monikers():
    devenum = client.CreateObject(CLSID_SystemDeviceEnum, interface=ICreateDevEnum)
    try:
        enum = devenum.CreateClassEnumerator(GUID(CLSID_VideoInputDeviceCategory), dwFlags=0)
    except Exception:                       # no video devices: the enumerator is empty (S_FALSE)
        return []
    found = []
    try:
        moniker, count = enum.Next(1)
    except ValueError:
        return found
    while count > 0:
        found.append(moniker)
        moniker, count = enum.Next(1)
    return found


def _name(moniker):
    bag = moniker.BindToStorage(0, 0, IPropertyBag._iid_).QueryInterface(IPropertyBag)
    return bag.Read("FriendlyName", pErrorLog=None)


def list_devices():
    """Friendly names of all DirectShow video input devices (physical and virtual), in index order."""
    names = []
    for i, moniker in enumerate(_enum_monikers()):
        try:
            names.append(_name(moniker))
        except Exception:                   # a device without a readable name is still selectable
            names.append(f"Camera {i + 1}")
    return names


class _Callback(COMObject):
    _com_interfaces_ = [qedit.ISampleGrabberCB]

    def __init__(self, on_buffer):
        self.on_buffer = on_buffer
        self.size = (0, 0)
        super().__init__()

    def SampleCB(self, this, SampleTime, pSample):
        return 0

    def BufferCB(self, this, SampleTime, pBuffer, BufferLen):
        self.on_buffer(pBuffer, BufferLen, self.size)
        return 0


def _pins(filter_):
    ins, outs = [], []
    enum = filter_.EnumPins()
    pin, count = enum.Next(1)
    while count > 0:
        (ins if pin.QueryDirection() == 0 else outs).append(pin)
        pin, count = enum.Next(1)
    return ins, outs


class Camera:
    """Preview graph: camera -> sample grabber (RGB24) -> null renderer.

    on_buffer(pointer, length, (width, height)) runs on a DirectShow thread; copy the data there.
    Create, run and stop on the same thread, with COM initialised.
    """

    def __init__(self, index, on_buffer):
        monikers = _enum_monikers()
        if index >= len(monikers):
            raise RuntimeError("Camera is no longer available.")
        graph = client.CreateObject(CLSID_FilterGraph, interface=qedit.IFilterGraph)
        self._graph = graph
        self._builder = graph.QueryInterface(qedit.IGraphBuilder)
        self._control = graph.QueryInterface(quartz.IMediaControl)
        source = monikers[index].BindToObject(0, 0, qedit.IBaseFilter._iid_).QueryInterface(qedit.IBaseFilter)
        grabber = client.CreateObject(GUID(CLSID_SampleGrabber), interface=qedit.IBaseFilter)
        sink = client.CreateObject(GUID(CLSID_NullRender), interface=qedit.IBaseFilter)
        for name, f in (("Camera", source), ("Grabber", grabber), ("Sink", sink)):
            graph.AddFilter(f, name)
        self._callback = _Callback(on_buffer)
        sg = grabber.QueryInterface(ISampleGrabber)
        media = qedit._AMMediaType()
        media.majortype, media.subtype = GUID(MEDIATYPE_Video), GUID(MEDIASUBTYPE_RGB24)
        sg.SetMediaType(media)
        sg.SetCallback(self._callback, 1)
        self._builder.Connect(_pins(source)[1][0], _pins(grabber)[0][0])   # DirectShow inserts any converter
        self._builder.Connect(_pins(grabber)[1][0], _pins(sink)[0][0])
        header = cast(sg.GetConnectedMediaType().pbFormat, POINTER(VIDEOINFOHEADER)).contents.bmi_header
        self._callback.size = (header.biWidth, header.biHeight)
        self._filters = (source, grabber, sink, sg)

    def run(self):
        self._control.Run()

    def stop(self):
        try:
            self._control.Stop()
        finally:
            self._filters = None
            self._callback = None
