"""Render an authorized source page in a process with no client-controlled command arguments."""
from ctypes import CDLL, POINTER, byref, c_char_p, c_int, c_void_p
from ctypes.util import find_library
import sys
from pathlib import Path
import tempfile
import shutil
from parser import run, office_pdf

source, target = Path(sys.argv[1]), Path(sys.argv[2])
if sys.argv[3] == "prepare":
    if source.suffix == '.pdf':
        shutil.copyfile(source, target)
    else:
        with tempfile.TemporaryDirectory(prefix='episteme-convert-') as temporary:
            shutil.copyfile(office_pdf(source, temporary), target)
    raise SystemExit(0)
page = int(sys.argv[3])
if page < 1 or page > 1000:
    raise ValueError('Invalid page')
if source.suffix in {'.pdf', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx'}:
    with tempfile.TemporaryDirectory(prefix='episteme-render-') as temporary:
        rendered = source if source.suffix == '.pdf' else office_pdf(source, temporary)
        run(['pdftoppm', '-f', str(page), '-l', str(page), '-r', '150', '-png', '-singlefile', str(rendered), str(target.with_suffix(''))])
elif source.suffix in {'.tif', '.tiff', '.bmp'}:
    # Use the same decoder as OCR so pixel coordinates remain aligned with the source.
    leptonica = CDLL(find_library('lept') or 'liblept.so.5')
    leptonica.pixRead.argtypes = [c_char_p]
    leptonica.pixRead.restype = c_void_p
    leptonica.pixWrite.argtypes = [c_char_p, c_void_p, c_int]
    leptonica.pixDestroy.argtypes = [POINTER(c_void_p)]
    pix = c_void_p(leptonica.pixRead(bytes(source)))
    if not pix:
        raise ValueError('Invalid raster source')
    try:
        if leptonica.pixWrite(bytes(target), pix, 3):  # IFF_PNG
            raise ValueError('Cannot render raster source')
    finally:
        leptonica.pixDestroy(byref(pix))
else:
    target.write_bytes(source.read_bytes())
