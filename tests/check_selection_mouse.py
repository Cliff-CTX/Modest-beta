"""Run only in an isolated factory Blender process."""
import sys
from pathlib import Path
import bpy
import addon_utils

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from modest import selection_mouse as mouse

addon_utils.enable('modest', default_set=True)
prefs = bpy.context.preferences.addons['modest'].preferences
assert prefs.selection_mouse
assert len(mouse._owned) == 3
prefs.selection_mouse = False
assert not mouse._owned
user = bpy.context.window_manager.keyconfigs.user.keymaps.new(
    name='3D View Tool: Tweak', space_type='VIEW_3D', region_type='WINDOW')
existing = user.keymap_items.new('mesh.loop_select', 'LEFTMOUSE', 'DOUBLE_CLICK', shift=True)
existing_id = existing.id
for _ in range(3):
    prefs.selection_mouse = True
    assert len(mouse._owned) == 3
    for (km, item), (value, shift, ctrl, mode) in zip(mouse._owned, mouse.BINDINGS):
        assert km.name == '3D View Tool: Tweak'
        assert item.idname == 'view3d.select_circle'
        assert (item.type, item.value, item.shift, item.ctrl, item.alt) == (
            'LEFTMOUSE', value, int(shift), int(ctrl), 0)
        assert item.properties.radius == 3 and item.properties.mode == mode
        assert item.properties.wait_for_input
    mouse.configure(True)
    assert len(mouse._owned) == 3
    prefs.selection_mouse = False
    assert not mouse._owned
    assert user.keymap_items.from_id(existing_id).active
prefs.selection_mouse = True
addon_utils.disable('modest', default_set=False)
assert not mouse._owned
assert user.keymap_items.from_id(existing_id).active
addon_utils.enable('modest', default_set=False)
assert bpy.context.preferences.addons['modest'].preferences.selection_mouse
assert len(mouse._owned) == 3
addon_utils.disable('modest', default_set=True)
assert not mouse._owned
user.keymap_items.remove(user.keymap_items.from_id(existing_id))
print('SELECTION_MOUSE_CHECK_PASSED', bpy.app.version_string)
