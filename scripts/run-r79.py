"""Start the R79 voice service from a source checkout."""
import os
from pathlib import Path
import runpy
import sys


def main():
    project = Path(__file__).resolve().parent.parent
    voice = project / 'main' / 'xiaozhi-server'
    (project / '.runtime').mkdir(exist_ok=True)
    os.chdir(voice)
    os.environ.setdefault('XIAOZHI_S31_VOICE_ROOT', str(voice))
    sys.path.insert(0, str(voice))
    runpy.run_path(str(voice / 'app.py'), run_name='__main__')


if __name__ == '__main__':
    main()

