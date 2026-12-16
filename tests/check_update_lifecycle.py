"""Factory Blender only; fake completed downloads, never contact GitHub."""
import sys
from pathlib import Path
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch
import bpy
import addon_utils

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import modest
from modest import update_ui as updates, keyframe_preview, material_tag, image_texture_batch

addon_utils.enable('modest', default_set=True)
prefs = bpy.context.preferences.addons['modest'].preferences
assert prefs.automatic_update_checks and prefs.automatic_install_updates
assert not updates.busy()
for registry in (keyframe_preview._sessions, image_texture_batch._dialogs):
    marker = object()
    registry.add(marker)
    assert updates.busy()
    registry.discard(marker)
material_tag._dialogs['test'] = object()
assert updates.busy()
material_tag._dialogs.pop('test')
assert not updates.busy()
image_texture_batch._dialogs.add(123)
image_texture_batch._before_load(None)
assert not image_texture_batch._dialogs

future = Future()
future.set_result(SimpleNamespace(version='99.0.0'))
updates._task = 'CHECK', future
with patch.object(updates, 'start_download') as download:
    updates.poll()
    download.assert_called_once_with(automatic=True)
prefs.automatic_install_updates = False
updates._task = 'CHECK', future
with patch.object(updates, 'start_download') as download:
    updates.poll()
    download.assert_not_called()
updates._downloaded = Path('not-an-actual-download.zip')
updates._download_automatic = True
with patch.object(updates, 'busy') as busy:
    assert updates.install_when_idle() is None
    busy.assert_not_called()
    assert updates._downloaded
prefs.automatic_install_updates = True
with patch.object(updates, 'busy', return_value=True):
    assert updates.install_when_idle() == .5
assert updates._downloaded
for timer in (updates.poll, updates.install_when_idle):
    if not bpy.app.timers.is_registered(timer):
        bpy.app.timers.register(timer, first_interval=3600)
addon_utils.disable('modest', default_set=False)
assert updates._task is updates._available is updates._downloaded is None
assert not any(bpy.app.timers.is_registered(timer) for timer in (
    updates.startup, updates.poll, updates.install_when_idle))
assert image_texture_batch._before_load not in bpy.app.handlers.load_pre
addon_utils.enable('modest', default_set=False)
assert bpy.context.preferences.addons['modest'].preferences.automatic_install_updates
addon_utils.disable('modest', default_set=True)
print('UPDATE_LIFECYCLE_CHECK_PASSED', bpy.app.version_string)
