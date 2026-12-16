"""Install the exact source ZIP through Blender's native local repository loader.

Run with --factory-startup and an isolated BLENDER_USER_CONFIG directory.
Only temporary package/repository paths are used. No existing preferences are saved.
"""
import importlib
import json
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZipFile

import addon_utils
import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build import build

errors = []
manifest = tomllib.loads((ROOT / 'modest/blender_manifest.toml').read_text())
with tempfile.TemporaryDirectory(prefix='modest-package-', dir=ROOT / 'tests') as stage:
    stage = Path(stage)
    archive_path = build(stage / 'modest-test.zip')
    with ZipFile(archive_path) as archive:
        expected = {p.name for p in (ROOT / 'modest').iterdir()
                    if p.suffix == '.py' or p.name in {'blender_manifest.toml', 'README.txt', 'LICENSE.txt'}}
        assert set(archive.namelist()) == expected
        for name in archive.namelist():
            assert archive.read(name) == (ROOT / 'modest' / name).read_bytes(), name

    directory = stage / 'repository'
    directory.mkdir()
    result = bpy.ops.preferences.extension_repo_add(
        name='Modest architecture checks', type='LOCAL',
        use_custom_directory=True, custom_directory=str(directory))
    assert 'FINISHED' in result
    repo = next(repo for repo in bpy.context.preferences.extensions.repos
                if Path(repo.directory).resolve() == directory.resolve())
    module_name = f'bl_ext.{repo.module}.modest'
    result = bpy.ops.extensions.package_install_files(
        'EXEC_DEFAULT', filepath=str(archive_path), repo=repo.module, enable_on_install=True)
    assert 'FINISHED' in result
    module = importlib.import_module(module_name)
    assert Path(module.__file__).resolve().is_relative_to(directory.resolve())
    # Blender consumes/removes bl_info for extensions, whose manifest owns metadata.
    assert module._manifest == manifest
    graph = importlib.import_module(module_name + '.graph')
    flow = importlib.import_module(module_name + '.selection_flow')
    helpers = importlib.import_module(module_name + '.pme_workflow_helpers')
    prefs = bpy.context.preferences.addons[module_name].preferences
    assert flow._prefs() is not None
    assert module_name in helpers.helper_command('collapse_all_modifiers')
    flags = ('graph_mouse', 'key_popup', 'channel_tree', 'material_tag', 'selection_flow')
    assert not any(getattr(prefs, name) for name in (*flags, 'occluded_selection'))
    for name in flags:
        setattr(prefs, name, True)
    assert flow._enabled
    addon_utils.disable(module_name, default_set=False,
                        handle_error=lambda exc: errors.append(str(exc)))
    assert not errors, errors
    assert not graph._dispatchers
    module = addon_utils.enable(module_name, default_set=False,
                                handle_error=lambda exc: errors.append(str(exc)))
    assert module is not None and not errors, errors
    prefs = bpy.context.preferences.addons[module_name].preferences
    assert all(getattr(prefs, name) for name in flags)
    for name in flags:
        setattr(prefs, name, False)
    fake = type('GraphContext', (), {'preferences': bpy.context.preferences,
                                    'area': type('Area', (), {'type': 'GRAPH_EDITOR'})(),
                                    'region': type('Region', (), {'type': 'WINDOW'})()})()
    assert not graph.MODEST_OT_graph_mouse.poll(fake)
    addon_utils.disable(module_name, default_set=True,
                        handle_error=lambda exc: errors.append(str(exc)))
    assert not errors, errors
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.load_post, bpy.app.handlers.load_post_fail):
        assert not any(getattr(callback, '__module__', '').startswith(module_name)
                       for callback in handlers)
    result = {'passed': True, 'blender': bpy.app.version_string,
              'version': manifest['version'], 'namespace': module_name,
              'source_bytes_match': True, 'native_install_and_reenable': True}
    (ROOT / 'tests/canonical-package-result.json').write_text(json.dumps(result, indent=2))
    print('CANONICAL_PACKAGE_PASS', json.dumps(result))
