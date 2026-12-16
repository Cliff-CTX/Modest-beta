"""Optional native selection-brush bindings for the 3D View Tweak tool.

Use the addon layer exclusively: disabling removes only our own items and
never edits saved user bindings, navigation or double-click gestures.
"""
import bpy

_owned = []
BINDINGS = (
    ('CLICK_DRAG', False, False, 'SET'),
    ('PRESS', True, False, 'ADD'),
    ('PRESS', False, True, 'SUB'),
)


def configure(enabled=False):
    unregister()
    if not enabled:
        return
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:
        return
    keymap = keyconfig.keymaps.new(
        name='3D View Tool: Tweak', space_type='VIEW_3D', region_type='WINDOW')
    try:
        for value, shift, ctrl, mode in BINDINGS:
            item = keymap.keymap_items.new(
                'view3d.select_circle', 'LEFTMOUSE', value, shift=shift, ctrl=ctrl)
            _owned.append((keymap, item))
            item.properties.radius = 3
            item.properties.mode = mode
            # Match the user's existing native Circle Select interaction.
            item.properties.wait_for_input = True
    except Exception:
        unregister()
        raise


def unregister():
    while _owned:
        keymap, item = _owned.pop()
        try:
            keymap.keymap_items.remove(item)
        except (ReferenceError, RuntimeError):
            # Blender may already have removed this RNA item during teardown.
            pass
