"""Reversible keyframe previews shared by existing-key and transform editing.

This module owns curve snapshots, live-session registration and the complete
verify/validate/restore/apply/rollback/close lifecycle. Dialogs own input focus.
"""
import math

EPS = 1e-5
_sessions = set()
KEY_FIELDS = ('co', 'handle_left', 'handle_right', 'handle_left_type', 'handle_right_type',
              'interpolation', 'easing', 'amplitude', 'back', 'period', 'type',
              'select_control_point', 'select_left_handle', 'select_right_handle')


def curve_state(curve):
    return [{name: tuple(getattr(key,name)) if name in {'co','handle_left','handle_right'}
             else getattr(key,name) for name in KEY_FIELDS} for key in curve.keyframe_points]


def restore_curve(curve, state):
    if len(curve.keyframe_points) != len(state):
        raise ValueError('The number of keys changed while previewing')
    for key, data in zip(curve.keyframe_points,state):
        # Restore full key identity as well as coordinates after a preview crossed
        # another key and Blender sorted the point array.
        for name in KEY_FIELDS:
            if name not in {'handle_left','handle_right'}:
                setattr(key,name,data[name])
        key.handle_left=data['handle_left']
        key.handle_right=data['handle_right']
    curve.update()


def refresh_animation(context, curves):
    for curve in curves:
        curve.id_data.update_tag()
    context.view_layer.update()
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def vector_kind(curve):
    leaf=curve.data_path.rsplit('.',1)[-1]
    if leaf in {'location','delta_location'}:
        return 'LOCATION'
    if leaf in {'rotation_euler','delta_rotation_euler'}:
        return 'ROTATION'
    if leaf in {'scale','delta_scale'}:
        return 'SCALE'
    return None


def editable_curve(curve):
    return not (curve.lock or curve.hide or len(curve.modifiers)) and curve.id_data.is_editable


def capture(targets):
    return [(f, k, tuple(k.co), tuple(k.handle_left), tuple(k.handle_right),
             k.handle_left_type, k.handle_right_type, k.interpolation)
            for f,k in targets]


def apply_edit(records, frame, values):
    """Validate all targets/collisions before an atomic edit; preserve handles."""
    if not math.isfinite(frame) or not all(math.isfinite(v) for v in values):
        raise ValueError('Frame and values must be finite numbers')
    if len(records) != len(values):
        raise ValueError('The dialog targets no longer match')
    for f,k,co,lh,rh,lt,rt,interp in records:
        if (not editable_curve(f) or tuple(k.co) != co
                or tuple(k.handle_left) != lh or tuple(k.handle_right) != rh):
            raise ValueError('A key changed while the dialog was open; reopen it')
        if any(other.as_pointer() != k.as_pointer() and abs(other.co.x-frame) < EPS
               for other in f.keyframe_points):
            raise ValueError(f'Frame {frame:g} already has a key on a displayed channel. Nothing changed.')
    curves = {f.as_pointer():f for f,*_ in records}
    # Snapshot entire affected curves: automatic-handle recalculation can affect neighbors.
    rollback = [(f, [(tuple(k.co),tuple(k.handle_left),tuple(k.handle_right)) for k in f.keyframe_points])
                for f in curves.values()]
    try:
        for (f,k,co,lh,rh,lt,rt,interp),value in zip(records,values):
            dx,dy = frame-co[0],value-co[1]
            k.co = (frame,value)
            k.handle_left = (lh[0]+dx,lh[1]+dy)
            k.handle_right = (rh[0]+dx,rh[1]+dy)
        for f in curves.values():
            f.update()
        for f in curves.values():
            f.id_data.update_tag()
    except Exception:
        for f,keys in rollback:
            # update() may have sorted points; restore the complete point sequence.
            for k,(co,lh,rh) in zip(f.keyframe_points, keys):
                k.co,k.handle_left,k.handle_right = co,lh,rh
            f.update()
        raise


def _check_destination(original, frame, source_frame):
    if any(abs(point['co'][0] - frame) < EPS
           and abs(point['co'][0] - source_frame) >= EPS for point in original):
        raise ValueError(f'Frame {frame:g} is occupied. Showing the last valid preview.')


class _PreviewSession:
    """The two editing paths supply state, restoration and mutation only."""

    def _start(self, context):
        self.context = context
        self.active = True
        self.expected = self.state()
        _sessions.add(self)

    def verify(self):
        if not self.active:
            raise ValueError('This preview has ended; reopen the dialog')
        if self.state() != self.expected:
            raise ValueError('Animation changed outside this dialog; reopen it')

    def refresh(self):
        refresh_animation(self.context, self.curves)

    def preview(self, frame, payload):
        self.verify()
        if not math.isfinite(frame):
            raise ValueError('Frame must be a finite number')
        # Reject invalid input before replacing the last valid preview.
        self._validate(frame, payload)
        self.restore()
        try:
            self._apply(frame, payload)
            self.expected = self.state()
            self.refresh()
        except Exception:
            self.restore()
            self.refresh()
            raise

    def close(self, commit=False):
        if not self.active:
            return
        try:
            self.verify()
            if not commit:
                self.restore()
                self.refresh()
        finally:
            self.active = False
            _sessions.discard(self)


class LiveSession(_PreviewSession):
    """Edit only existing keys, preserving every affected curve's identity."""

    def __init__(self, targets, context):
        self.specs = [(curve, float(point.co.x)) for curve, point in targets]
        self.curves = list({curve.as_pointer(): curve for curve, _ in targets}.values())
        self.original = [curve_state(curve) for curve in self.curves]
        self._start(context)

    def state(self):
        return [curve_state(curve) for curve in self.curves]

    def restore(self):
        for curve, original in zip(self.curves, self.original):
            restore_curve(curve, original)
        self.expected = self.state()

    def _validate(self, frame, values):
        if len(values) != len(self.specs):
            raise ValueError('The dialog targets no longer match')
        if not all(math.isfinite(value) for value in values):
            raise ValueError('Values must be finite numbers')
        for curve, source_frame in self.specs:
            if not editable_curve(curve):
                raise ValueError('This channel is no longer editable')
            original = self.original[self.curves.index(curve)]
            _check_destination(original, frame, source_frame)

    def _apply(self, frame, values):
        targets = [(curve, next(point for point in curve.keyframe_points
                                if abs(point.co.x - source_frame) < EPS))
                   for curve, source_frame in self.specs]
        apply_edit(capture(targets), frame, values)


class TransformSession(_PreviewSession):
    """Preview a transform group, including reversible missing-key creation."""

    def __init__(self, model, context):
        self.model = model
        self.entries = model['entries']
        self.owner = model['owner']
        self.bag = model['bag']
        self.paths = {entry['path'] for entry in self.entries}
        self.curves = list({entry['curve'].as_pointer(): entry['curve']
                            for entry in self.entries if entry['curve']}.values())
        self.original = [curve_state(curve) for curve in self.curves]
        self.created = []
        self.static = {}
        self._start(context)

    def state(self):
        return sorted((curve.data_path, curve.array_index, curve_state(curve))
                      for curve in self.bag.fcurves if curve.data_path in self.paths)

    def restore(self):
        for curve in self.created:
            self.bag.fcurves.remove(curve)
        self.created.clear()
        for curve, original in zip(self.curves, self.original):
            points = curve.keyframe_points
            while len(points) > len(original):
                points.remove(points[-1], fast=True)
            if len(points) < len(original):
                points.add(len(original) - len(points))
            restore_curve(curve, original)
        for (path, index), value in self.static.items():
            self.owner.path_resolve(path)[index] = value
        self.static.clear()
        self.expected = self.state()

    def refresh(self):
        self.owner.update_tag()
        refresh_animation(self.context, list(self.bag.fcurves))

    def _validate(self, frame, payload):
        if len(payload) != len(self.entries):
            raise ValueError('The dialog targets no longer match')
        for entry, (enabled, value) in zip(self.entries, payload):
            if not math.isfinite(value):
                raise ValueError('Values must be finite numbers')
            if entry['original_key'] and not enabled:
                raise ValueError('Existing keys cannot be removed here')
            if enabled and (not entry['editable']
                            or (entry['curve'] and not editable_curve(entry['curve']))):
                raise ValueError('This channel is not editable')
            if enabled and entry['curve']:
                original = self.original[self.curves.index(entry['curve'])]
                _check_destination(original, frame, self.model['frame'])

    def _apply(self, frame, payload):
        existing, values = [], []
        for entry, (enabled, value) in zip(self.entries, payload):
            if not enabled:
                continue
            curve = entry['curve']
            if curve is None:
                axis = entry['path'], entry['index']
                self.static[axis] = self.owner.path_resolve(axis[0])[axis[1]]
                curve = self.bag.fcurves.new(entry['path'], index=entry['index'])
                self.created.append(curve)
            if entry['original_key']:
                point = next(point for point in curve.keyframe_points
                             if abs(point.co.x - self.model['frame']) < EPS)
                existing.append((curve, point))
                values.append(value)
            else:
                point = curve.keyframe_points.insert(frame, value, options={'FAST'})
                point.handle_left_type = point.handle_right_type = 'AUTO_CLAMPED'
                curve.update()
        if existing:
            apply_edit(capture(existing), frame, values)


def begin(targets, context, *, model=None):
    """Start one owned preview for the dialog's existing-key or transform path."""
    return LiveSession(targets, context) if model is None else TransformSession(model, context)


def cancel_all():
    """Restore all active previews, leaving unrelated outside edits intact."""
    for session in list(_sessions):
        try:
            session.close()
        except (ReferenceError, ValueError, RuntimeError) as error:
            print('Modest preview cleanup:', error)
