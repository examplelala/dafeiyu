"""Machine-local credentials, encrypted with DPAPI on Windows, never exported."""
import base64
import ctypes
import json
import os
from pathlib import Path
import tempfile


def _dpapi(data, decrypt=False):
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    outgoing = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise RuntimeError('本机凭据加解密失败')
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        ctypes.windll.kernel32.LocalFree(outgoing.data)


class SecretStore:
    def __init__(self, base):
        self.path = Path(base) / 'input-secrets'

    def write(self, key, value):
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        raw = json.dumps(value, ensure_ascii=False).encode()
        payload = {'dpapi': os.name == 'nt', 'data': base64.b64encode(_dpapi(raw) if os.name == 'nt' else raw).decode()}
        with tempfile.NamedTemporaryFile(dir=self.path, delete=False) as f:
            os.chmod(f.name, 0o600)
            f.write(json.dumps(payload).encode())
            temporary = f.name
        os.replace(temporary, self.path / (key + '.json'))

    def read(self, key):
        path = self.path / (key + '.json')
        if not path.is_file():
            return {}
        payload = json.loads(path.read_text())
        raw = base64.b64decode(payload['data'])
        return json.loads(_dpapi(raw, True) if payload['dpapi'] else raw)
