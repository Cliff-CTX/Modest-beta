# SPDX-License-Identifier: GPL-3.0-or-later
"""Update checks and verified installation through Blender's extension installer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tomllib

import bpy
from . import releases


_executor = None
_task = None
_available = None
_downloaded = None
_download_automatic = False
_status = ''
VERSION = tomllib.loads(Path(__file__).with_name('blender_manifest.toml').read_text(encoding='utf8'))['version']


def preferences():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def repository():
    parts = __package__.split('.')
    if len(parts) == 3 and parts[0] == 'bl_ext':
        return next((repo.module for repo in bpy.context.preferences.extensions.repos
                     if repo.enabled and repo.module == parts[1]), None)


def busy():
    from . import keyframe_preview, keyframes, material_tag, image_texture_batch
    from .window_observers import is_passive
    return (bool(keyframe_preview._sessions or keyframes._focus_owners
                 or material_tag._dialogs or image_texture_batch._dialogs)
            or bpy.app.is_job_running('RENDER')
            or any(not is_passive(op) for window in bpy.context.window_manager.windows
                   for op in window.modal_operators if op is not None))


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {'VIEW_3D', 'PREFERENCES'}:
                area.tag_redraw()


def start(kind, function, *args):
    global _executor, _task, _status
    if _task or not bpy.app.online_access:
        return False
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='modest-updates')
    _task = kind, _executor.submit(function, *args)
    _status = 'Checking GitHub…' if kind == 'CHECK' else 'Downloading the update…'
    if not bpy.app.timers.is_registered(poll):
        bpy.app.timers.register(poll, first_interval=.2, persistent=True)
    redraw()
    return True


def start_download(*, automatic=False):
    global _download_automatic
    if _task or not bpy.app.online_access or not _available or not repository():
        return False
    _download_automatic = automatic
    directory = bpy.utils.extension_path_user(__package__, path='updates', create=True)
    return start('DOWNLOAD', releases.download, directory, _available)


def poll():
    global _task, _available, _downloaded, _status
    if not _task:
        return None
    kind, future = _task
    if not future.done():
        return .2
    _task = None
    try:
        result = future.result()
        if kind == 'CHECK':
            _available = result
            _status = f'Modest {VERSION} is up to date' if not result else f'Version {result.version} is available'
            if result and preferences() and preferences().automatic_install_updates:
                start_download(automatic=True)
        else:
            _downloaded = result
            _status = 'Waiting for active tools or dialogs to finish…' if busy() else 'Update ready to install'
            if not bpy.app.timers.is_registered(install_when_idle):
                bpy.app.timers.register(install_when_idle, first_interval=.2, persistent=True)
    except Exception as error:
        _status = f'Update failed: {error}'
    redraw()
    return .2 if _task else None


def install_when_idle():
    global _status, _downloaded
    if not _downloaded:
        return None
    if not preferences():
        return None
    if _download_automatic and not preferences().automatic_install_updates:
        _status = 'Update downloaded. Use Download & Install when ready.'
        redraw()
        return None
    if busy():
        return .5
    if not bpy.app.online_access:
        _status = 'Allow Online Access is off. The downloaded update is cached.'
        redraw()
        return None
    repo = repository()
    if not repo:
        _status = 'The extension repository is unavailable'
        redraw()
        return None
    path, _downloaded = _downloaded, None
    try:
        # Native installation unregisters and reloads this module.
        result = bpy.ops.extensions.package_install_files(
            'EXEC_DEFAULT', filepath=str(path), repo=repo, enable_on_install=True)
        if 'FINISHED' not in result:
            raise RuntimeError('Blender did not complete the update')
    except RuntimeError as error:
        _status = f'Installation failed: {error}'
        redraw()
    return None


def startup():
    prefs = preferences()
    if prefs and prefs.automatic_update_checks and repository() and bpy.app.online_access:
        start('CHECK', releases.check, VERSION)
    return None


class MODEST_OT_check_update(bpy.types.Operator):
    bl_idname = 'modest.check_update'
    bl_label = 'Check for Updates'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        if not bpy.app.online_access:
            self.report({'INFO'}, 'Enable Allow Online Access to check GitHub')
            return {'CANCELLED'}
        return {'FINISHED'} if start('CHECK', releases.check, VERSION) else {'CANCELLED'}


class MODEST_OT_install_update(bpy.types.Operator):
    bl_idname = 'modest.install_update'
    bl_label = 'Download & Install'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        return {'FINISHED'} if start_download() else {'CANCELLED'}


def draw(layout, context):
    header, body = layout.panel('modest_updates', default_closed=True)
    header.label(text='Updates')
    if body is None:
        return
    prefs = preferences()
    body.prop(prefs, 'automatic_update_checks')
    body.prop(prefs, 'automatic_install_updates')
    row = body.row()
    row.enabled = _task is None and bpy.app.online_access
    row.operator('modest.check_update', icon='FILE_REFRESH')
    if _available:
        row.operator('modest.install_update', icon='IMPORT')
    if not bpy.app.online_access:
        body.label(text='Enable Allow Online Access to check GitHub.')
    if _status:
        body.label(text=_status, translate=False)


_CLASSES = (MODEST_OT_check_update, MODEST_OT_install_update)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(startup, first_interval=3)


def unregister():
    global _executor, _task, _available, _downloaded, _status
    for timer in (startup, poll, install_when_idle):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    if _executor:
        _executor.shutdown(wait=False, cancel_futures=True)
        _executor = None
    _task = _available = _downloaded = None
    _status = ''
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
