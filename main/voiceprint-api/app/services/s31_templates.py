"""Current-user DPAPI templates bound to the device credential and original enrollment."""
from hashlib import sha256
import hmac
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import numpy as np
import win32crypt

ID = re.compile('[0-9a-f]{32}')
REVISION = re.compile('[0-9a-f]{64}')
FORMAT = b'S31-3DSPEAKER-512-v1\0'


class Templates:
    def __init__(self, store, dimension=512):
        if dimension not in (512,192):
            raise ValueError('Unsupported enrollment dimension')
        self.dimension=dimension
        self.legacy = store / 'profiles'
        self.directory = store / ('xinnan-3dspeaker-v1' if dimension==512 else 'xinnan-witness-192-v1')
        self.directory.mkdir(exist_ok=True)

    def binding(self, primary, speaker, revision):
        if not (ID.fullmatch(primary or '') and ID.fullmatch(speaker or '') and REVISION.fullmatch(revision or '')):
            raise ValueError('Invalid enrollment binding')
        original = (self.legacy / (primary+'.dpapi')).read_bytes()
        return (FORMAT if self.dimension==512 else b'S31-WITNESS192-v1\0') + bytes.fromhex(primary+speaker+revision) + sha256(original).digest()

    def read(self, primary, speaker, revision):
        binding = self.binding(primary, speaker, revision)
        sealed = (self.directory/(speaker+'.dpapi')).read_bytes()
        _, record = win32crypt.CryptUnprotectData(sealed, None, None, None, 0)
        if len(record) != len(binding)+self.dimension*4 or not hmac.compare_digest(record[:len(binding)],binding):
            raise ValueError('Template binding changed')
        vector = np.frombuffer(record, dtype='<f4', offset=len(binding))
        if not np.isfinite(vector).all() or not .99 <= np.linalg.norm(vector) <= 1.01:
            raise ValueError('Invalid template')
        return vector

    def create(self, primary, speaker, revision, vector, expected_binding=None):
        binding = self.binding(primary, speaker, revision)
        if expected_binding is not None and not hmac.compare_digest(binding,expected_binding):
            raise ValueError('Primary enrollment changed during verification')
        vector = np.asarray(vector,dtype='<f4')
        if vector.shape != (self.dimension,) or not np.isfinite(vector).all() or not .99 <= np.linalg.norm(vector) <= 1.01:
            raise ValueError('Invalid enrollment vector')
        destination = self.directory/(speaker+'.dpapi')
        if destination.exists():
            if not np.allclose(self.read(primary,speaker,revision), vector, rtol=1e-5, atol=1e-6):
                raise ValueError('Conflicting enrollment')
            return
        sealed = win32crypt.CryptProtectData(binding+vector.tobytes(),'S31 3D-Speaker enrollment',None,None,None,0)
        with NamedTemporaryFile(dir=self.directory,suffix='.pending',delete=False) as stream:
            temp = Path(stream.name)
            stream.write(sealed)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if not hmac.compare_digest(binding,self.binding(primary,speaker,revision)):
                raise ValueError('Primary enrollment changed')
            os.link(temp,destination)
        finally:
            temp.unlink(missing_ok=True)

