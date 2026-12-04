"""Run the isolated lifecycle soak with a clean test configuration (no APIs)."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=600)
    parser.add_argument('--devices', type=int, default=32)
    parser.add_argument('--persistent-devices', type=int, default=None,
                        help='devices retaining one session throughout (default: one quarter, up to 8)')
    parser.add_argument('--report', type=Path, default=Path('output/stress/voice-lifecycle-soak.json'))
    args = parser.parse_args()
    if args.seconds <= 0 or not 1 <= args.devices <= 128:
        parser.error('seconds must be positive; devices must be between 1 and 128')
    persistent = min(8, args.devices // 4) if args.persistent_devices is None else args.persistent_devices
    if not 0 <= persistent <= args.devices:
        parser.error('persistent-devices must be between 0 and devices')
    root = Path(__file__).resolve().parents[1]
    report = args.report.resolve()
    with tempfile.TemporaryDirectory(prefix='xiaozhi-isolated-soak-') as temporary:
        config = Path(temporary) / 'test-config.yaml'
        config.write_text('{}\n', encoding='utf-8')
        env = dict(os.environ, RUN_LIVE_API_TESTS='0', PYTEST_CONFIG_FILE=str(config),
                   XIAOZHI_SOAK_SECONDS=str(args.seconds), XIAOZHI_SOAK_DEVICES=str(args.devices),
                   XIAOZHI_SOAK_PERSISTENT_DEVICES=str(persistent),
                   XIAOZHI_SOAK_REPORT=str(report))
        return subprocess.call([sys.executable, '-m', 'pytest',
                                'tests/stress/test_voice_lifecycle_soak.py', '-q', '-s', '--tb=short'],
                               cwd=root, env=env)


if __name__ == '__main__':
    raise SystemExit(main())
