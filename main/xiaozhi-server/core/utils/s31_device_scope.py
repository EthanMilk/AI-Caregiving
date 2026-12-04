"""Share the deployment's S31 device selector across voice components."""
import os
import re

_candidate = os.getenv('XIAOZHI_S31_DEVICE_MAC', '').strip().lower()
S31_DEVICE_MAC = (_candidate if re.fullmatch(r'[0-9a-f]{2}(?::[0-9a-f]{2}){5}', _candidate)
                  else '02:00:00:00:00:31')
