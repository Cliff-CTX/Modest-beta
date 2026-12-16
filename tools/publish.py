"""Stage reviewed source and optionally publish the Modest GitHub release."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tomllib

from build import build

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'distribution/github-modest'
REPO = 'Cliff-CTX/Modest-beta'


def run(*args):
    return subprocess.run(args, cwd=STAGE, check=True, text=True,
                          capture_output=True).stdout.strip()


def prepare():
    if not (STAGE / '.git').is_dir():
        raise RuntimeError('Clone Cliff-CTX/Modest-beta into distribution/github-modest first')
    if run('git', 'status', '--porcelain'):
        raise RuntimeError('The release checkout has pending changes; inspect it first')
    manifest = tomllib.loads((ROOT / 'modest/blender_manifest.toml').read_text(encoding='utf-8'))
    archive = build()
    for folder in ('modest', 'tools'):
        destination = STAGE / folder
        destination.mkdir(exist_ok=True)
        for source in (ROOT / folder).iterdir():
            if source.is_file() and source.suffix in {'.py', '.toml', '.txt'}:
                shutil.copy2(source, destination / source.name)
    tests = STAGE / 'tests'
    tests.mkdir(exist_ok=True)
    for name in ('check_updates.py', 'check_update_lifecycle.py', 'check_selection_mouse.py',
                 'check_canonical_package.py'):
        shutil.copy2(ROOT / 'tests' / name, tests / name)
    shutil.copy2(ROOT / 'modest/LICENSE.txt', STAGE / 'LICENSE')
    (STAGE / '.gitignore').write_text(
        '__pycache__/\n*.pyc\nreleases/\ndistribution/\ntests/*-result.json\n', encoding='utf-8')
    (STAGE / 'README.md').write_text(
        '# Modest\n\nModular modeling and animation workflow tools for Blender 5.2.3+.\n\n'
        'Download the latest extension ZIP from [Releases](https://github.com/' + REPO + '/releases/latest) '
        'and use Preferences → Get Extensions → Install from Disk.\n\n'
        'Features include graph mouse controls, grouped keyframe values with live preview, '
        'channel-tree expansion, material tagging, occluded-selection overlays, Q tool return '
        'and selection mouse controls. Modest Bevel is a separate extension.\n\n'
        'Updates are checked and installed automatically by default when Blender Online Access '
        'is enabled. Both settings can be changed in Modest preferences. Installation waits '
        'until active tools, renders and Modest dialogs finish. Downloads are verified by '
        'size, SHA-256 and extension identity before Blender installs them.\n\n'
        'Build: `python tools/build.py`. Publish a reviewed version: `python tools/publish.py --publish`. '
        'The publishing script uses an isolated checkout at `distribution/github-modest`.\n\n'
        'License: GPL-3.0-only. See LICENSE.\n', encoding='utf-8')
    entry = dict(manifest)
    entry.pop('permissions', None)
    entry.update(archive_url=f'https://github.com/{REPO}/releases/download/v{manifest["version"]}/{archive.name}',
                 archive_size=archive.stat().st_size,
                 archive_hash='sha256:' + hashlib.sha256(archive.read_bytes()).hexdigest())
    (STAGE / 'index.json').write_text(json.dumps(
        {'version': 'v1', 'blocklist': [], 'data': [entry]}, indent=2) + '\n', encoding='utf-8')
    (STAGE / 'index.html').write_text(
        '<!doctype html><meta charset="utf-8"><title>Modest</title>'
        f'<h1>Modest {manifest["version"]}</h1><p>Blender extension, GPLv3.</p>'
        f'<a href="{entry["archive_url"]}">Download extension ZIP</a>'
        f'<p><a href="https://github.com/{REPO}/releases">Releases and updates</a></p>', encoding='utf-8')
    return archive, manifest['version']


def publish(archive, version):
    tag = 'v' + version
    run('git', 'add', '--', 'modest', 'tools', 'tests', 'README.md', 'LICENSE',
        '.gitignore', 'index.json', 'index.html')
    run('git', 'commit', '-m', 'Modest ' + version + ': verified automatic updates and selection mouse controls')
    run('git', 'tag', '-a', tag, '-m', 'Modest ' + version)
    run('git', 'push', 'origin', 'main', tag)
    run('gh', 'release', 'create', tag, str(archive), str(archive.with_suffix('.sha256')),
        '--repo', REPO, '--verify-tag', '--title', 'Modest ' + version,
        '--notes', 'Blender 5.2.3+. Verified automatic updates, independent selection mouse controls '
        '(enabled by default), and consolidated preview/observer lifetimes. GPL-3.0-only. '
        'Modest Bevel remains separate.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish', action='store_true')
    options = parser.parse_args()
    archive, version = prepare()
    if options.publish:
        publish(archive, version)
    print(archive)
