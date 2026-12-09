"""Apply the Fada overlay to a fresh copy of the exact exported Gateway."""
import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
import subprocess
from zipfile import ZipFile


SOURCE_DIGEST = '282196961fe55840cecfd27650e1390b86e28fc49ebe738c1149623c8b6d17e0'
ROOT = Path(__file__).resolve().parent
FILES = (
    'migrations/000101_fada_personal_providers.up.sql',
    'migrations/000101_fada_personal_providers.down.sql',
    'internal/store/pg/fada_personal_providers.go',
    'internal/providerresolve/fada_personal.go',
    'internal/providerresolve/fada_personal_test.go',
    'internal/http/fada_personal.go',
    'internal/http/fada_personal_test.go',
)


def prepare(archive, destination):
    with archive.open('rb') as source:
        if file_digest(source,'sha256').hexdigest() != SOURCE_DIGEST:
            raise SystemExit('Archive does not match the exported Gateway ed8578e')
    destination.mkdir()
    with ZipFile(archive) as source:
        source.extractall(destination)
    gateway=destination/'GoClaw-Gateway'
    patch=ROOT/'company-registry.patch'
    subprocess.run(['git','apply','--check',str(patch)],cwd=gateway,check=True)
    subprocess.run(['git','apply',str(patch)],cwd=gateway,check=True)
    for path in FILES:
        target=gateway/path
        with target.open('xb') as out:
            out.write((ROOT/path).read_bytes())
    return gateway


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    print(prepare(args.archive.resolve(),args.destination.resolve()))
