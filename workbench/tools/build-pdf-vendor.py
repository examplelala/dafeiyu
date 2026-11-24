"""Copy the pinned PDF.js runtime from a verified release tarball. No npm at runtime."""
import argparse
import base64
import hashlib
from pathlib import Path
import tarfile

VERSION = '6.5.438'
INTEGRITY = 'vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA=='
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('tarball', type=Path, help='npm pack pdfjs-dist@6.5.438 --ignore-scripts')
args = parser.parse_args()
if hashlib.sha512(args.tarball.read_bytes()).digest() != base64.b64decode(INTEGRITY):
    raise SystemExit('PDF.js release integrity mismatch')
target = Path(__file__).resolve().parents[1] / 'static' / 'vendor' / ('pdfjs-' + VERSION)
with tarfile.open(args.tarball) as archive:
    for member in archive.getmembers():
        name = member.name
        if not member.isfile():
            continue
        if name in ('package/build/pdf.min.mjs', 'package/build/pdf.worker.min.mjs'):
            relative = Path(name).name
        elif name == 'package/LICENSE':
            relative = 'LICENSE'
        elif name.startswith(('package/cmaps/', 'package/standard_fonts/')):
            relative = name.removeprefix('package/')
        else:
            continue
        if '..' in Path(relative).parts or Path(relative).is_absolute():
            raise SystemExit('Invalid release member')
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.extractfile(member) as source:
            destination.write_bytes(source.read())
print('PDF.js ' + VERSION + ' runtime ready')
