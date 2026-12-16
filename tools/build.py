"""Assemble the extension directly from reviewed source, without rewriting it."""
import argparse
import hashlib
from pathlib import Path
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'modest'


def build(output=None):
    manifest = tomllib.loads((PACKAGE / 'blender_manifest.toml').read_text(encoding='utf-8'))
    if manifest['id'] != 'modest' or manifest['type'] != 'add-on':
        raise ValueError('This builder packages the Modest extension only')
    destination = Path(output) if output else ROOT / 'releases' / f"modest-{manifest['version']}.zip"
    destination.parent.mkdir(parents=True, exist_ok=True)
    sources = sorted(PACKAGE.glob('*.py')) + [
        PACKAGE / 'blender_manifest.toml', PACKAGE / 'README.txt', PACKAGE / 'LICENSE.txt',
    ]
    for source in sources:
        if source.suffix == '.py':
            compile(source.read_text(encoding='utf-8-sig'), str(source), 'exec')
    temporary = destination.with_suffix('.tmp')
    try:
        with ZipFile(temporary, 'w', ZIP_DEFLATED) as archive:
            for source in sources:
                archive.write(source, source.name)
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None:
                raise ValueError('The built extension ZIP is corrupt')
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    destination.with_suffix('.sha256').write_text(digest + '  ' + destination.name + '\n', encoding='ascii')
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    print(build(args.output))
