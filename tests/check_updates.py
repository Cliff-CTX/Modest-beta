"""Release selection and archive validation without Blender or network access."""
import hashlib
from io import BytesIO
import importlib.util
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile


source = Path(__file__).resolve().parents[1]/'modest/releases.py'
spec = importlib.util.spec_from_file_location('modest_releases', source)
releases = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = releases
spec.loader.exec_module(releases)


def archive(entries=None):
    stream = BytesIO()
    manifest = 'id="modest"\ntype="add-on"\nversion="0.2.0"\n'
    with ZipFile(stream, 'w') as package:
        for name,value in (entries or {'__init__.py':'', 'blender_manifest.toml':manifest}).items():
            package.writestr(name,value)
    return stream.getvalue()


def release(data):
    return releases.Release('0.2.0', 'https://api.github.com/repos/Cliff-CTX/Modest-beta/releases/assets/42',
                            hashlib.sha256(data).hexdigest(),len(data))


class UpdateTests(unittest.TestCase):
    def test_selects_verified_newest_installer(self):
        asset = {'id':42, 'name':'modest-0.2.0.zip', 'digest':'sha256:'+'a'*64, 'size':200}
        payload = [{'tag_name':'v0.2.0', 'assets':[asset]}]
        candidate = releases.newer_release(payload, '0.1.1')
        self.assertEqual(candidate.version,'0.2.0')
        self.assertEqual(candidate.url, release(b'').url)
        self.assertIsNone(releases.newer_release(payload,'0.2.0'))
        for field,value in (('name','other.zip'),('digest',''),('size',0)):
            bad = dict(asset)
            bad[field] = value
            self.assertIsNone(releases.newer_release([{'tag_name':'v0.2.0','assets':[bad]}],'0.1.1'))

    def test_rejects_drafts_and_prereleases(self):
        asset = {'id':42, 'name':'modest-0.2.0.zip', 'digest':'sha256:'+'a'*64, 'size':200}
        for flag in ('draft','prerelease'):
            self.assertIsNone(releases.newer_release([{'tag_name':'v0.2.0','assets':[asset],flag:True}],'0.1.1'))

    def test_validates_content_and_hash(self):
        data = archive()
        releases.validate_archive(data, release(data))
        with self.assertRaises(ValueError):
            releases.validate_archive(data+b'changed', release(data))
        wrong = archive({'__init__.py':'','blender_manifest.toml':'id="other"\ntype="add-on"\nversion="0.2.0"'})
        with self.assertRaises(ValueError):
            releases.validate_archive(wrong, release(wrong))

    def test_bundled_manual_is_allowed_but_arbitrary_text_is_not(self):
        for name in ('README.txt', 'unexpected.txt'):
            stream = BytesIO(archive())
            with ZipFile(stream, 'a') as package:
                package.writestr(name, 'A short manual')
            data = stream.getvalue()
            if name == 'README.txt':
                releases.validate_archive(data, release(data))
            else:
                with self.assertRaises(ValueError):
                    releases.validate_archive(data, release(data))

    def test_rejects_path_traversal_and_case_duplicates(self):
        data = archive()
        for name in ('../escape.py','nested/escape.py','C:\\escape.py'):
            stream = BytesIO(data)
            with ZipFile(stream,'a') as package:
                package.writestr(name,'')
            bad = stream.getvalue()
            with self.assertRaises(ValueError):
                releases.validate_archive(bad, release(bad))
        stream = BytesIO(data)
        with ZipFile(stream,'a') as package:
            package.writestr('__INIT__.py','')
        bad = stream.getvalue()
        with self.assertRaises(ValueError):
            releases.validate_archive(bad, release(bad))

    def test_download_hosts_are_explicit(self):
        for url in ('http://api.github.com/test','https://api.github.com.evil.example/test','https://user@api.github.com/test'):
            with self.assertRaises(ValueError):
                releases.checked_url(url, releases.ASSET_HOSTS)


if __name__ == '__main__':
    unittest.main()
