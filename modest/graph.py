"""Scoped input routing and commit-only key editing; no shared keymap mutations."""
import math
import time
import bpy
from .window_observers import WindowObservers
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, StringProperty

_items = {'mouse': [], 'popup': []}
_registered = []
_rmb_clicks = {}
_dispatchers = {}
_mouse_enabled = False
_popup_enabled = False
_tree_enabled = False


_observer_lifetime = WindowObservers(_dispatchers, lambda: _mouse_enabled,
    lambda: bpy.ops.modest.graph_dispatch('INVOKE_DEFAULT'),
    'MODEST_OT_graph_dispatch', area_type=None)


def stop_dispatchers():
    _observer_lifetime.stop(ensure_dispatchers)


def ensure_dispatchers():
    return _observer_lifetime.ensure()


@persistent
def before_load(_):
    from .keyframes import cancel_previews
    cancel_previews()
    stop_dispatchers()
    _rmb_clicks.clear()


@persistent
def after_load(_):
    _observer_lifetime.start(ensure_dispatchers)


class MODEST_OT_graph_dispatch(bpy.types.Operator):
    """Observe presses before shared View2D; never change a native keymap."""
    bl_idname = 'modest.graph_dispatch'
    bl_label = 'Modest Graph Mouse Dispatcher'
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        self._window_key = context.window.as_pointer()
        if self._window_key in _dispatchers or not _mouse_enabled:
            return {'CANCELLED'}
        self._alive = True
        _dispatchers[self._window_key] = self
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if not self._alive or not _mouse_enabled:
            if _dispatchers.get(self._window_key) == self:
                _dispatchers.pop(self._window_key, None)
            return {'FINISHED', 'PASS_THROUGH'}
        if event.ctrl or event.alt or event.oskey:
            return {'PASS_THROUGH'}
        if event.type == 'MIDDLEMOUSE' and event.value == 'PRESS':
            action = 'PAN' if event.shift else 'VALUE'
        elif (event.type == 'RIGHTMOUSE' and not event.shift
              and event.value in {'PRESS', 'DOUBLE_CLICK'}):
            action = 'MENU' if event.value == 'DOUBLE_CLICK' else 'TIME'
        else:
            return {'PASS_THROUGH'}
        for area in context.window.screen.areas:
            if area.type != 'GRAPH_EDITOR':
                continue
            # Sidebars/HUDs may overlap the canvas rectangle. They retain their
            # native inputs; checking only WINDOW bounds would capture them.
            if any(r.type != 'WINDOW' and r.width > 1 and r.height > 1
                   and r.x <= event.mouse_x < r.x + r.width
                   and r.y <= event.mouse_y < r.y + r.height for r in area.regions):
                continue
            for region in area.regions:
                if (region.type == 'WINDOW' and region.x <= event.mouse_x < region.x + region.width
                    and region.y <= event.mouse_y < region.y + region.height):
                    with bpy.context.temp_override(area=area, region=region):
                        if action == 'TIME' and is_rmb_double(context, event):
                            action = 'MENU'
                        result = bpy.ops.modest.graph_mouse('INVOKE_DEFAULT', action=action,
                                                            routed=True)
                    return {'RUNNING_MODAL'} if 'FINISHED' in result else {'PASS_THROUGH'}
        return {'PASS_THROUGH'}


def selection_signature(context):
    """Plain values only: a preceding real drag must not become a double-click."""
    return tuple((curve.as_pointer(), tuple((tuple(k.co), tuple(k.handle_left),
                  tuple(k.handle_right)) for k in curve.keyframe_points
                  if k.select_control_point or k.select_left_handle or k.select_right_handle))
                 for curve in (getattr(context, 'editable_fcurves', None) or ()))


def is_rmb_double(context, event):
    """Use the actual routing event, before nested operator invocation copies it."""
    window_key = context.window.as_pointer()
    now = time.monotonic()
    point = (event.mouse_x, event.mouse_y)
    signature = selection_signature(context)
    previous = _rmb_clicks.pop(window_key, None)
    if (previous and event.type_prev == 'RIGHTMOUSE' and event.value_prev == 'RELEASE'
        and previous['area'] == context.area.as_pointer()
        and now - previous['time'] <= context.preferences.inputs.mouse_double_click_time / 1000.0
        and sum((a-b)**2 for a,b in zip(point, previous['point']))
            <= context.preferences.inputs.drag_threshold_mouse**2
        and signature == previous['selection']):
        return True
    _rmb_clicks[window_key] = {'time': now, 'point': point,
        'area': context.area.as_pointer(), 'selection': signature}
    return False


def graph_window(context):
    return bool(context.area and context.area.type == 'GRAPH_EDITOR'
                and context.region and context.region.type == 'WINDOW')


def editable(context):
    return graph_window(context) and context.space_data.mode == 'FCURVES'


def display_scale(curve):
    # Blender's Graph Editor displays Euler/axis-angle rotation in degrees.
    angular = (curve.data_path.endswith('rotation_euler') or
               (curve.data_path.endswith('rotation_axis_angle') and curve.array_index == 0))
    return 180.0 / math.pi if angular else 1.0


def nearest_key(context, x, y, radius=10):
    """Pixel-space key centers only, independent of current selection/playhead."""
    owners = list(getattr(context, 'selected_editable_objects', ()) or ())
    active = getattr(context, 'active_object', None)
    if active is not None and active not in owners:
        owners.append(active)
    # FCurve.id_data is an Action in modern Blender, not the animated Object.
    ambiguous_actions = set()
    for owner in owners:
        ad = getattr(owner, 'animation_data', None)
        if ad and (ad.use_tweak_mode or (ad.use_nla and len(ad.nla_tracks))):
            if ad.action:
                ambiguous_actions.add(ad.action.as_pointer())
    best = None
    distance = radius * radius
    for curve in context.editable_fcurves or ():
        if curve.hide or curve.lock or len(curve.modifiers):
            continue
        if curve.id_data.as_pointer() in ambiguous_actions:
            continue
        owner = curve.id_data
        ad = getattr(owner, 'animation_data', None)
        if ad and (ad.use_tweak_mode or ad.nla_tracks):
            # Display mapping may be affected by NLA. Refuse ambiguous picking.
            continue
        scale = display_scale(curve)
        for key in curve.keyframe_points:
            px, py = context.region.view2d.view_to_region(key.co.x, key.co.y * scale, clip=False)
            d = (px - x) ** 2 + (py - y) ** 2
            if d < distance:
                best = (curve, key)
                distance = d
    return best


def targets_at_frame(curves, clicked, frame):
    """Location vector popup only includes existing, editable sibling keys."""
    candidates = [clicked]
    if clicked.data_path.endswith('location'):
        candidates = [f for f in curves if f.id_data == clicked.id_data
                      and f.data_path == clicked.data_path and 0 <= f.array_index < 3]
    targets = []
    for curve in candidates:
        if curve.hide or curve.lock or len(curve.modifiers):
            continue
        for key in curve.keyframe_points:
            if abs(key.co.x - frame) < 1e-5:
                targets.append((curve, key))
                break
    return sorted(targets, key=lambda pair: pair[0].array_index)


def set_value(curve, key, value):
    delta = value - key.co.y
    # Move manual handles with the key. update() recomputes automatic handles.
    key.handle_left.y += delta
    key.handle_right.y += delta
    key.co.y = value


class MODEST_OT_graph_mouse(bpy.types.Operator):
    bl_idname = 'modest.graph_mouse'
    bl_label = 'Modest Graph Mouse'
    bl_options = {'INTERNAL'}
    binding_owner: StringProperty(default='modest.mouse.v1', options={'HIDDEN'})
    routed: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    action: EnumProperty(items=[('VALUE', 'Values', ''), ('TIME', 'Timing', ''),
        ('PAN', 'Pan', ''), ('MENU', 'Context Menu', '')])

    @classmethod
    def poll(cls, context):
        prefs = context.preferences.addons.get(__package__)
        return graph_window(context) and (not prefs or prefs.preferences.graph_mouse)

    def invoke(self, context, event):
        window_key = context.window.as_pointer()
        if self.action == 'TIME' and not self.routed:
            if is_rmb_double(context, event):
                bpy.ops.wm.call_menu('INVOKE_DEFAULT', name='GRAPH_MT_context_menu')
                return {'FINISHED'}
        elif self.action == 'MENU':
            _rmb_clicks.pop(window_key, None)
        if self.action in {'VALUE', 'TIME'}:
            if not bpy.ops.transform.translate.poll():
                return {'PASS_THROUGH'}
            # Start on the actual button press, as the original add-on did.
            # Delaying until MOUSEMOVE loses the originating release button.
            # Explicit undo keeps the native transform's transaction enabled
            # when invoked through this Python routing operator.
            status = bpy.ops.transform.translate('INVOKE_DEFAULT', True,
                constraint_axis=(self.action == 'TIME', self.action == 'VALUE', False),
                release_confirm=True, cursor_transform=False)
        elif self.action == 'PAN':
            status = bpy.ops.view2d.pan('INVOKE_DEFAULT')
        else:
            status = bpy.ops.wm.call_menu('INVOKE_DEFAULT', name='GRAPH_MT_context_menu')
        if 'CANCELLED' in status:
            return {'PASS_THROUGH'}
        return {'FINISHED'}  # The native operator owns any modal handler/undo.

from .keyframes import MODEST_OT_key_values, MODEST_OT_popup_focus
CLASSES = (MODEST_OT_graph_dispatch, MODEST_OT_graph_mouse, MODEST_OT_popup_focus, MODEST_OT_key_values)
MOUSE = (
    ('Graph Editor', 'GRAPH_EDITOR', 'MIDDLEMOUSE', 'PRESS', False, 'VALUE'),
    ('Graph Editor', 'GRAPH_EDITOR', 'MIDDLEMOUSE', 'PRESS', True, 'PAN'),
    ('Graph Editor', 'GRAPH_EDITOR', 'RIGHTMOUSE', 'PRESS', False, 'TIME'),
    ('Graph Editor', 'GRAPH_EDITOR', 'RIGHTMOUSE', 'DOUBLE_CLICK', False, 'MENU'),
)


def remove_items(section):
    if section == 'mouse':
        _rmb_clicks.clear()
    if section == 'popup':
        from .keyframes import cancel_previews
        cancel_previews()
    for km, kmi in reversed(_items[section]):
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass  # Already removed externally.
    _items[section].clear()
    bpy.context.window_manager.keyconfigs.update()
    # Saved user fallbacks may outlive a Blender session. Only remove explicitly
    # stamped bindings created by this module, never arbitrary user shortcuts.
    user = bpy.context.window_manager.keyconfigs.user
    if user:
        for km in user.keymaps:
            for k in list(km.keymap_items):
                if (k.idname in {'modest.graph_mouse','modest.key_values'} and k.properties
                    and k.properties.is_property_set('binding_owner')
                    and k.properties.binding_owner == 'modest.'+section+'.v1'):
                    km.keymap_items.remove(k)


def enable(section):
    if _items[section]:
        return
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return
    specs = MOUSE if section == 'mouse' else (
        ('Graph Editor', 'GRAPH_EDITOR', 'LEFTMOUSE', 'DOUBLE_CLICK', False, None),
        ('Dopesheet', 'DOPESHEET_EDITOR', 'LEFTMOUSE', 'DOUBLE_CLICK', False, None),)
    try:
        for name, space, key, event, shift, action in specs:
            km = kc.keymaps.new(name=name, space_type=space, region_type='WINDOW')
            item = km.keymap_items.new('modest.graph_mouse' if action else 'modest.key_values',
                key, event, shift=shift, head=True)
            _items[section].append((km, item))
            item.properties.binding_owner = 'modest.'+section+'.v1'
            if action:
                item.properties.action = action
        bpy.context.window_manager.keyconfigs.update()
        # Modified user maps can suppress new addon projections. Install a marked
        # user route only when the effective map actually lacks this exact action.
        user = bpy.context.window_manager.keyconfigs.user
        for name,space,key,event,shift,action in specs:
            km = user.keymaps.get(name) if user else None
            op = 'modest.graph_mouse' if action else 'modest.key_values'
            matches = [k for k in km.keymap_items if k.type == key and k.value == event
                and bool(k.shift) == shift and not(k.ctrl or k.alt or k.oskey) and k.active] if km else []
            # Existing modified user maps can put a native pan before an addon
            # projection. Add a stamped head route rather than disabling it.
            first_owns = bool(matches and matches[0].idname == op
                and (not action or matches[0].properties.action == action))
            if km and (not first_owns if section == 'mouse' else not any(k.idname == op and k.type == key and k.value == event
                and bool(k.shift) == shift and not(k.ctrl or k.alt or k.oskey)
                and (not action or k.properties.action == action) and k.active for k in km.keymap_items)):
                item = km.keymap_items.new(op,key,event,shift=shift,head=True)
                _items[section].append((km,item))
                item.properties.binding_owner='modest.'+section+'.v1'
                if action:
                    item.properties.action=action
    except Exception:
        remove_items(section)
        raise


def configure(mouse=False, popup=False, tree=False):
    global _mouse_enabled, _popup_enabled, _tree_enabled
    _mouse_enabled = bool(mouse)
    _popup_enabled = bool(popup)
    _tree_enabled = bool(tree)
    if not mouse:
        stop_dispatchers()
    if not popup:
        from .keyframes import cancel_previews
        cancel_previews()
    for section, active in [('mouse', mouse), ('popup', popup or tree)]:
        if active:
            enable(section)
        else:
            remove_items(section)
    bpy.context.window_manager.keyconfigs.update()
    if mouse and not bpy.app.background:
        # addon_utils.register() runs under _RestrictContext. Starting an
        # operator here aborts the entire addon; the first timer runs afterward.
        _observer_lifetime.start(ensure_dispatchers)


def register():
    try:
        for cls in CLASSES:
            if cls not in _registered:
                bpy.utils.register_class(cls)
                _registered.append(cls)
        remove_items('mouse')
        remove_items('popup')
        _observer_lifetime.load_handlers(before_load, after_load, True)
    except Exception:
        unregister()
        raise


def unregister():
    _observer_lifetime.load_handlers(before_load, after_load, False)
    configure(False, False)
    for cls in reversed(_registered):
        bpy.utils.unregister_class(cls)
    _registered.clear()

