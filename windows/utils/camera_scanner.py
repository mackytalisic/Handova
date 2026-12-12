"""In-app QR camera scanning for Windows: DirectShow (pygrabber) frames decoded with pyzbar.

No browser, no OpenCV. DirectShow lists physical webcams and virtual/phone cameras
(DroidCam, Iriun, Camo, OBS, ...). Every COM object lives on the worker thread that created it.
"""
import ctypes
import threading
import time


def _com_init():
    import comtypes
    try:
        comtypes.CoInitialize()
        return True
    except OSError:
        return False


def _com_done(inited):
    if inited:
        import comtypes
        try:
            comtypes.CoUninitialize()
        except OSError:
            pass


def list_cameras():
    """Return the DirectShow video-input names, in device-index order. Call from a worker thread."""
    inited = _com_init()
    try:
        from .dshow import list_devices
        return list_devices()
    finally:
        _com_done(inited)


class CameraScanner:
    """Open one camera on a worker thread; call on_frame(PIL preview) and on_code(text) / on_error(exc)."""

    def __init__(self, index, on_frame, on_code, on_error, previous=None):
        self.index = index
        self._on_frame, self._on_code, self._on_error = on_frame, on_code, on_error
        self._stop = threading.Event()
        self._previous = previous
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def alive(self):
        return self._thread.is_alive()

    def _run(self):
        if self._previous is not None:            # a camera can only be opened once: wait for the old one to close
            self._previous._thread.join(5)
        inited = _com_init()
        graph = None
        try:
            from PIL import Image
            from .dshow import Camera
            from .qr import decode_qr_image

            holder, lock = {}, threading.Lock()

            def on_buffer(pointer, length, size):
                now = time.monotonic()
                if now - holder.get("t", 0) < 0.1 or length <= 0:   # ~10 fps is plenty for QR codes
                    return
                holder["t"] = now
                data = ctypes.string_at(ctypes.cast(pointer, ctypes.c_void_p).value, length)
                with lock:
                    holder["frame"] = (data, size)

            graph = Camera(self.index, on_buffer)
            graph.run()

            idle = 0.0
            while not self._stop.is_set():
                time.sleep(0.05)
                with lock:
                    item = holder.pop("frame", None)
                if item is None:
                    idle += 0.05
                    if idle > 8:
                        raise RuntimeError("The camera produced no video. It may be in use by another app.")
                    continue
                idle = 0.0
                data, (width, height) = item
                rows = abs(height)
                stride = len(data) // rows
                # RGB24 DIB data is BGR; positive biHeight means bottom-up rows.
                image = Image.frombuffer("RGB", (width, rows), data, "raw", "BGR", stride,
                                         -1 if height > 0 else 1)
                if self._stop.is_set():
                    break
                text = decode_qr_image(image)
                preview = image.copy()
                preview.thumbnail((320, 240))
                self._on_frame(preview)
                if text:
                    self._stop.set()
                    self._on_code(text)
        except Exception as exc:
            if not self._stop.is_set():
                self._on_error(exc)
        finally:
            if graph is not None:
                try:
                    graph.stop()
                except Exception:
                    pass
                graph = None
            _com_done(inited)
