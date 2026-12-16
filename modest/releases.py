# SPDX-License-Identifier: GPL-3.0-or-later
"""Discover and verify public Modest release archives."""
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import tomllib
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile


REPOSITORY = 'Cliff-CTX/Modest-beta'
API_ROOT = f'https://api.github.com/repos/{REPOSITORY}'
ASSET_HOSTS = {'api.github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com', 'github.com'}
MAX_BYTES = 8 * 1024 * 1024
VERSION_TAG = re.compile(r'v?(\d+\.\d+\.\d+)')


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    digest: str
    size: int


def version_key(version):
    return tuple(map(int, version.split('.')))


def newer_release(payload, installed):
    if not isinstance(payload, list):
        raise ValueError('GitHub returned an unexpected release list')
    candidates = []
    for item in payload:
        match = VERSION_TAG.fullmatch(item.get('tag_name', ''))
        if not match or item.get('draft') or item.get('prerelease'):
            continue
        version = match[1]
        if version_key(version) <= version_key(installed):
            continue
        for asset in item.get('assets', ()):
            digest = asset.get('digest') or ''
            size = asset.get('size', 0)
            identifier = asset.get('id')
            if (asset.get('name') == f'modest-{version}.zip'
                    and re.fullmatch(r'sha256:[a-f0-9]{64}', digest)
                    and type(identifier) is int and identifier > 0
                    and type(size) is int and 0 < size <= MAX_BYTES):
                candidates.append(Release(version, f'{API_ROOT}/releases/assets/{identifier}', digest[7:], size))
    return max(candidates, key=lambda release: version_key(release.version), default=None)


def checked_url(url, hosts):
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc not in hosts:
        raise ValueError('Unexpected update download host')


def request(url, hosts, *, binary=False, timeout=15):
    class Redirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, message, headers, new_url):
            checked_url(new_url, hosts)
            redirected = super().redirect_request(req, fp, code, message, headers, new_url)
            if redirected and urlsplit(new_url).netloc != 'api.github.com':
                redirected.remove_header('Authorization')
            return redirected

    checked_url(url, hosts)
    headers = {'User-Agent': 'Modest', 'Accept': 'application/octet-stream' if binary else 'application/vnd.github+json'}
    return build_opener(Redirect()).open(Request(url, headers=headers), timeout=timeout)


def check(installed):
    with request(f'{API_ROOT}/releases?per_page=20', {'api.github.com'}) as response:
        data = response.read(2*1024*1024+1)
    if len(data) > 2*1024*1024:
        raise ValueError('GitHub release list is too large')
    return newer_release(json.loads(data), installed)


def validate_archive(data, release):
    if len(data) != release.size or hashlib.sha256(data).hexdigest() != release.digest:
        raise ValueError('The downloaded update failed its size or SHA-256 check')
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        names = {entry.filename.casefold() for entry in entries}
        if len(entries) != len(names) or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise ValueError('Invalid update archive size or duplicate files')
        if {'__init__.py', 'blender_manifest.toml'} - names:
            raise ValueError('The update is missing its extension manifest or entry point')
        for entry in entries:
            name = entry.filename
            path = PurePosixPath(name)
            if (len(path.parts) != 1 or path.name != name or '\\' in name or ':' in name
                    or entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16)
                    or not (name.endswith('.py') or name in {
                        'blender_manifest.toml', 'README.txt', 'LICENSE.txt'})):
                raise ValueError(f'Unexpected file in update archive: {name}')
        manifest = tomllib.loads(archive.read('blender_manifest.toml').decode('utf8'))
        if (manifest.get('id') != 'modest' or manifest.get('type') != 'add-on'
                or manifest.get('version') != release.version):
            raise ValueError('The update manifest does not match this Modest release')


def download(directory, release):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f'modest-{release.version}.zip'
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        staging = Path(temporary) / destination.name
        with request(release.url, ASSET_HOSTS, binary=True, timeout=30) as response:
            data = response.read(release.size+1)
        validate_archive(data, release)
        staging.write_bytes(data)
        staging.replace(destination)
    return destination
