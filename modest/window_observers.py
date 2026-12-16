"""Shared lifetime for passive per-window observers; input policy stays with owners."""
import bpy
from weakref import WeakSet

_owners = WeakSet()

def is_passive(op):
    return any(op.bl_idname == owner.name for owner in _owners)

class WindowObservers:
    def __init__(self, instances, enabled, invoke, name, area_type=None):
        self.instances, self.enabled, self.invoke = instances, enabled, invoke
        self.name, self.area_type = name, area_type
        _owners.add(self)

    def stop(self, callback):
        for op in list(self.instances.values()):
            try:
                op._alive = False
            except ReferenceError:
                pass
        self.instances.clear()
        if bpy.app.timers.is_registered(callback):
            bpy.app.timers.unregister(callback)

    def ensure(self):
        if not self.enabled() or bpy.app.background:
            return None
        context = bpy.context
        manager = getattr(context, 'window_manager', None)
        if manager is None or not hasattr(context, 'temp_override'):
            return .1
        windows = list(manager.windows)
        present = {w.as_pointer() for w in windows}
        for key in list(self.instances):
            if key not in present:
                op = self.instances.pop(key)
                try:
                    op._alive = False
                except ReferenceError:
                    pass
        for window in windows:
            if window.as_pointer() in self.instances or window.screen is None:
                continue
            for area in window.screen.areas:
                if self.area_type and area.type != self.area_type:
                    continue
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region:
                    with context.temp_override(window=window, area=area, region=region):
                        self.invoke()
                    break
        return .5

    def start(self, callback):
        if self.enabled() and not bpy.app.background and not bpy.app.timers.is_registered(callback):
            bpy.app.timers.register(callback, first_interval=.1)

    def load_handlers(self, before, after, add):
        for name, callback in (('load_pre', before), ('load_post', after), ('load_post_fail', after)):
            handlers = getattr(bpy.app.handlers, name, None)
            if handlers is None:
                continue
            if add and callback not in handlers:
                handlers.append(callback)
            elif not add and callback in handlers:
                handlers.remove(callback)
