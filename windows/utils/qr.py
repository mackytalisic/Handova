"""Lightweight QR decoding for image files and clipboard images."""
from pathlib import Path


def decode_qr_image(source):
    """Return the first decoded QR payload from a path or Pillow image, or None."""
    from PIL import Image
    from pyzbar.pyzbar import decode

    if isinstance(source, (str, Path)):
        with Image.open(source) as image:
            symbols = decode(image.convert("RGB"))
    else:
        symbols = decode(source.convert("RGB"))
    for symbol in symbols:
        if symbol.type == "QRCODE":
            return symbol.data.decode("utf-8", "replace")
    return None


def decode_qr_clipboard():
    """Decode a copied image/file list, or return copied text for the Handova parser."""
    from PIL import Image, ImageGrab

    content = ImageGrab.grabclipboard()
    if isinstance(content, Image.Image):
        return decode_qr_image(content)
    if isinstance(content, (list, tuple)):
        for item in content:
            try:
                decoded = decode_qr_image(item)
            except (OSError, ValueError):
                continue
            if decoded:
                return decoded
        return None
    return content.strip() if isinstance(content, str) and content.strip() else None
