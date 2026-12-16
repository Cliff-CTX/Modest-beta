"""Reversible native Q confirmation and Mesh Edit Mode return to selection.

Q press belongs to the native modal operation; a passive window observer sees
Q release after it finishes. No event injection or geometry writes.
Native modal keymaps are shared across modes: this is a separate opt-in.
"""
import bpy
from .window_observers import WindowObservers, is_passive
import json
from bpy.app.handlers import persistent

MIN_VERSION = (5, 2, 3)
CONFIRM_MAPS = {
    'Standard Modal Map': 'APPLY',
    'Transform Modal Map': 'CONFIRM',
    'Bevel Modal Map': 'CONFIRM',
    'Knife Tool Modal Map': 'CONFIRM',
}
_owned = []
_claims = []
_enabled = False
_native_q = False
_observers = {}
_startup_attempts = 0


def _startup_configure():
    global _startup_attempts
    prefs = _prefs()
    if prefs is None:
        return None
    if prefs.selection_flow and prefs.selection_flow_native_q:
        kc = bpy.context.window_manager.keyconfigs.user
        if any(kc.keymaps.get(name) is None for name in CONFIRM_MAPS):
            _startup_attempts += 1
            if _startup_attempts < 30:
                return 0.2
            print('Modest selection flow: native keymaps unavailable; feature not activated.')
            return None
    configure(prefs.selection_flow, prefs.selection_flow_native_q)
    return None


def defer_configure():
    global _startup_attempts
    _startup_attempts = 0
    if not bpy.app.timers.is_registered(_startup_configure):
        bpy.app.timers.register(_startup_configure, first_interval=0.2)


def _prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def _save_ledger():
    prefs = _prefs()
    if prefs is not None and hasattr(prefs, 'selection_flow_owned'):
        entries = list(_claims)
        prefs.selection_flow_owned = json.dumps(entries) if entries else ''


def _remove_saved_items():
    """Remove saved user-layer items after a restart, matching ID and signature."""
    prefs = _prefs()
    if prefs is None or not getattr(prefs, 'selection_flow_owned', ''):
        return
    try:
        ledger = json.loads(prefs.selection_flow_owned)
        if not isinstance(ledger, list) or any(
                not isinstance(claim, list) or len(claim) not in {3, 4}
                or not isinstance(claim[0], str) or not isinstance(claim[1], int)
                or not isinstance(claim[2], str)
                or (len(claim) == 4 and not isinstance(claim[3], dict))
                for claim in ledger):
            raise ValueError('Invalid ownership records')
    except (ValueError, TypeError) as exc:
        # Unknown ownership must never authorize removing user shortcuts.
        print('Modest selection flow: ignoring invalid saved ownership ledger:', exc)
        return
    _remove_claims(ledger)
    prefs.selection_flow_owned = ''


def _remove_claims(claims):
    # Blender materializes user-map diffs after an update, changing item IDs
    # and invalidating RNA handles. We only claim Q when no matching user Q
    # existed. Resolve the exact saved ID, or a single unchanged signature.
    kc = bpy.context.window_manager.keyconfigs.user
    for claim in claims:
        name, item_id, action = claim[:3]
        # Old ledgers recorded only the original unmodified Q binding.
        signature = claim[3] if len(claim) > 3 else dict(
            type='Q', value='PRESS', shift=0, ctrl=0, alt=0, oskey=0,
            any=False, key_modifier='NONE', repeat=False, direction='ANY', active=True)
        km = kc.keymaps.get(name)
        if km is None:
            continue
        original = km.keymap_items.from_id(item_id)
        if original is not None:
            if original.propvalue == action and binding_signature(original) == signature:
                km.keymap_items.remove(original)
            # A user edit relinquishes ownership. Do not delete a different
            # matching item just because the original now has another signature.
            continue
        candidates = [k for k in km.keymap_items
                      if k.propvalue == action and binding_signature(k) == signature]
        if len(candidates) == 1:
            km.keymap_items.remove(candidates[0])
        elif candidates:
            raise RuntimeError('Ambiguous owned Q bindings in ' + name)


def binding_signature(kmi):
    return {name: getattr(kmi, name) for name in (
        'type', 'value', 'shift', 'ctrl', 'alt', 'oskey', 'any',
        'key_modifier', 'repeat', 'direction', 'active')}


def matches_plain_q_press(kmi):
    """Blender modifier values: 0 absent, 1 required, -1 either state."""
    return (kmi.active and kmi.type == 'Q' and kmi.value in {'PRESS', 'ANY'}
            and kmi.key_modifier == 'NONE'
            and (kmi.any or all(getattr(kmi, name) in {0, -1}
                               for name in ('shift', 'ctrl', 'alt', 'oskey'))))


def viewport_under_pointer(window, event):
    """Resolve the event, not the modal handler's invoking area/region."""
    def contains(rect):
        return (rect.width > 1 and rect.height > 1
                and rect.x <= event.mouse_x < rect.x + rect.width
                and rect.y <= event.mouse_y < rect.y + rect.height)
    for area in window.screen.areas:
        if area.type != 'VIEW_3D' or not contains(area):
            continue
        # Sidebars, headers and HUDs can overlap the WINDOW rectangle.
        if any(contains(r) for r in area.regions if r.type != 'WINDOW'):
            return None
        region = next((r for r in area.regions if r.type == 'WINDOW' and contains(r)), None)
        if region is not None:
            return area, region
    return None


def blocking_operators(window):
    return [op for op in window.modal_operators if not is_passive(op)]


class MODEST_OT_selection_observer(bpy.types.Operator):
    bl_idname = 'modest.selection_observer'
    bl_label = 'Modest Selection Return Observer'
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        key = context.window.as_pointer()
        if key in _observers or not _enabled:
            return {'CANCELLED'}
        self._alive = True
        self._window_key = key
        _observers[key] = self
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if not self._alive or not _enabled:
            return {'FINISHED'}
        if (event.type == 'Q' and event.value == 'RELEASE'
                and not (event.shift or event.ctrl or event.alt or event.oskey)):
            target = viewport_under_pointer(context.window, event)
            if target is not None:
                area, region = target
                with context.temp_override(window=context.window, area=area, region=region):
                    if MODEST_OT_return_to_select.poll(context):
                        bpy.ops.modest.return_to_select()
        return {'PASS_THROUGH'}


_observer_lifetime = WindowObservers(_observers, lambda: _enabled,
    lambda: bpy.ops.modest.selection_observer('INVOKE_DEFAULT'),
    'MODEST_OT_selection_observer', area_type='VIEW_3D')


def _stop_observers():
    _observer_lifetime.stop(_ensure_observers)


def _ensure_observers():
    return _observer_lifetime.ensure()


@persistent
def _before_load(_):
    _stop_observers()


@persistent
def _after_load(_):
    _observer_lifetime.start(_ensure_observers)


class MODEST_OT_return_to_select(bpy.types.Operator):
    bl_idname = 'modest.return_to_select'
    bl_label = 'Drop Tool / Return to Selection'
    bl_description = 'Return to Tweak without changing the mesh selection'

    @classmethod
    def poll(cls, context):
        return (bpy.app.version >= MIN_VERSION and _enabled
                and context.mode == 'EDIT_MESH'
                and context.area is not None and context.area.type == 'VIEW_3D'
                and context.region is not None and context.region.type == 'WINDOW'
                and context.window is not None
                and not blocking_operators(context.window))

    def execute(self, context):
        tool = context.workspace.tools.from_space_view3d_mode('EDIT_MESH', create=False)
        if tool is None or tool.idname != 'builtin.select':
            bpy.ops.wm.tool_set_by_id(name='builtin.select', cycle=False)
        return {'FINISHED'}


def _remove_owned():
    _remove_claims(_claims)
    _owned.clear()
    _claims.clear()
    _save_ledger()


def configure(enabled=False, native_q=False):
    """Only remove our exact items; never enable/disable another owner's item."""
    global _enabled, _native_q
    _stop_observers()
    if not _owned:
        _remove_saved_items()
    _remove_owned()
    _enabled = bool(enabled) and bpy.app.version >= MIN_VERSION
    _native_q = _enabled and bool(native_q)
    if not _enabled:
        return
    wm = bpy.context.window_manager
    try:
        if _native_q:
            for name, action in CONFIRM_MAPS.items():
                km = wm.keyconfigs.user.keymaps.get(name)
                if km is None or not km.is_modal:
                    raise RuntimeError('Missing native modal keymap: ' + name)
                conflicts = [k for k in km.keymap_items if matches_plain_q_press(k)]
                if conflicts:
                    if all(k.propvalue == action for k in conflicts):
                        continue  # Existing user confirmation is preserved, not adopted.
                    raise RuntimeError('Q already has a different action in ' + name)
                kmi = km.keymap_items.new_modal(action, 'Q', 'PRESS')
                _owned.append((km, kmi))
                _claims.append([name, kmi.id, action, binding_signature(kmi)])
        wm.keyconfigs.update()
        _save_ledger()
        _ensure_observers()
        _observer_lifetime.start(_ensure_observers)
    except Exception:
        _stop_observers()
        _remove_owned()
        _enabled = _native_q = False
        raise


def register():
    try:
        for cls in (MODEST_OT_return_to_select, MODEST_OT_selection_observer):
            if getattr(bpy.types, cls.__name__, None) is None:
                bpy.utils.register_class(cls)
        _observer_lifetime.load_handlers(_before_load, _after_load, True)
    except Exception:
        unregister()
        raise


def unregister():
    _observer_lifetime.load_handlers(_before_load, _after_load, False)
    if bpy.app.timers.is_registered(_startup_configure):
        bpy.app.timers.unregister(_startup_configure)
    try:
        configure(False)
    finally:
        for cls in (MODEST_OT_selection_observer, MODEST_OT_return_to_select):
            if getattr(bpy.types, cls.__name__, None) is not None:
                bpy.utils.unregister_class(cls)
