"""Generate an immutable, synthetic-only seed script inside the build context."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'next/tools'), str(ROOT / 'next/migration')]
import server
from build_gate import prepare_atomic_import
from export_demo import export
from export_profiles import export as export_profiles


def seed(output: Path):
    migration = ROOT / 'next/migration'
    with tempfile.TemporaryDirectory(prefix='saures-stage-') as directory:
        tmp = Path(directory)
        server.DB = tmp / 'demo.sqlite3'
        server.init(True)
        demo, profiles = tmp / 'baseline.sql', tmp / 'profiles.sql'
        export(server.DB, demo)
        export_profiles(server.DB, profiles)
        prepare_atomic_import(output, migration / 'initialize_guard.sql', demo,
                              migration / 'core.sql', profiles,
                              migration / 'auth-dev/002_rate_limits.sql',
                              migration / 'auth-dev/003_restore_fence.sql')


if __name__ == '__main__':
    seed(Path(sys.argv[1]))
