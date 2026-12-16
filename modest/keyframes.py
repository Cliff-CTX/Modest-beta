"""AE-style key values and timing. Picking uses native Dope Sheet filtering."""
import math
import bpy
from bpy.props import BoolProperty, BoolVectorProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

from . import keyframe_preview as preview
from .keyframe_preview import (
    EPS, KEY_FIELDS, LiveSession, apply_edit, capture, curve_state, editable_curve,
    refresh_animation, restore_curve, vector_kind,
)

# Compatibility for scripts that inspected the original session set.
_sessions = preview._sessions
_focus_owners = {}



def cancel_previews():
    for owner in list(_focus_owners.values()):
        owner._focus_alive=False
    _focus_owners.clear()
    preview.cancel_all()


def dialog_frame(self):
    # Editing values alone must not silently snap an existing subframe key.
    if getattr(self, 'frame_ready', False) and not self.frame_dirty:
        return self._frame
    return self.frame


def frame_changed(self, context):
    # These RNA flags are also accessible from OperatorProperties callbacks.
    if self.frame_ready:
        self.frame_dirty = True
    preview_changed(self, context)


def preview_changed(self,context):
    session=getattr(self,'_session',None)
    if not session or getattr(self,'_updating',False):
        return
    self._updating=True
    try:
        session.preview(dialog_frame(self),self.pending_values())
        self._preview_error=''
    except (ReferenceError,ValueError,RuntimeError) as exc:
        self._preview_error=str(exc)
    finally:
        self._updating=False


def focus_request(event):
    """Only the initial plain Tab/Shift-Tab belongs to the focus bridge."""
    if event.type == 'TAB' and event.value == 'PRESS' and not (event.ctrl or event.alt or event.oskey):
        return 'FRAME' if event.shift else 'FIRST'
    return None


def centered_dialog(context, operator, event, width=280):
    """Compensate native OK-button anchoring using this compact dialog's rows.

    Blender exposes no popup position argument. Shift only the creation anchor,
    immediately restoring the physical pointer in finally. No simulated clicks,
    key events or persistent cursor changes. Native window-edge clamping stays.
    Theme/font differences mean footprint centering is approximate.
    """
    scale=context.preferences.system.ui_scale
    model=getattr(operator,'_model',None)
    fields=(1+len(model['entries'])+len(model['groups']) if model else
            4 if operator._kind in {'LOCATION','ROTATION','SCALE'} else 2)
    height=(fields+3.1)*20*scale+14*scale
    x,y=event.mouse_x,event.mouse_y
    # Native Windows dialogs put the pointer about 40% across their width and
    # one button-row above their bottom. Center that footprint around the click.
    anchor_x=round(x-0.1*width*scale)
    anchor_y=round(y-(height/2-20*scale))
    window=context.window
    try:
        window.cursor_warp(anchor_x,anchor_y)
        return context.window_manager.invoke_props_dialog(operator,width=width,title='')
    finally:
        window.cursor_warp(x,y)


class MODEST_OT_popup_focus(bpy.types.Operator):
    bl_idname='modest.popup_focus'
    bl_label='Modest Popup Keyboard Focus'
    bl_options={'INTERNAL'}
    token: StringProperty(options={'HIDDEN','SKIP_SAVE'})

    def invoke(self,context,event):
        if self.token not in _focus_owners:
            return {'CANCELLED'}
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,context,event):
        owner=_focus_owners.get(self.token)
        if not owner or not getattr(owner,'_focus_alive',False):
            return {'FINISHED','PASS_THROUGH'}
        request=focus_request(event)
        if request:
            owner._focus_requested=request
            region=getattr(owner,'_popup_region',None)
            try:
                if region:
                    region.tag_refresh_ui()
                    region.tag_redraw()
            except ReferenceError:
                return {'FINISHED','PASS_THROUGH'}
            # One-shot bridge. Subsequent Tab events use Blender's native text
            # field traversal, so nothing intercepts Tab outside this dialog.
            return {'FINISHED'}
        if event.type in {'ESC','RET','NUMPAD_ENTER','WINDOW_DEACTIVATE'}:
            return {'FINISHED','PASS_THROUGH'}
        if event.value == 'PRESS' and (getattr(event,'unicode','') or event.type in {'BACK_SPACE','DEL'}):
            # The user entered a field with the mouse and is already typing.
            return {'FINISHED','PASS_THROUGH'}
        return {'PASS_THROUGH'}


def animation_window(context):
    if not (context.area and context.region and context.region.type == 'WINDOW'):
        return False
    if context.area.type == 'GRAPH_EDITOR':
        return context.space_data.mode == 'FCURVES' and not context.space_data.use_normalization
    return (context.area.type == 'DOPESHEET_EDITOR'
            and context.space_data.mode in {'DOPESHEET', 'ACTION', 'TIMELINE'})


def location(curve):
    return curve.data_path == 'location' or curve.data_path.endswith(('.location', '.delta_location')) or curve.data_path == 'delta_location'


def angular(curve):
    return (curve.data_path.endswith(('rotation_euler', 'delta_rotation_euler')) or
            (curve.data_path.endswith('rotation_axis_angle') and curve.array_index == 0))






def channel_curves(clicked):
    """Get the same action slot's curves, never another object's action slot."""
    action = clicked.id_data
    if hasattr(action, 'layers') and len(action.layers):
        for layer in action.layers:
            for strip in layer.strips:
                for bag in getattr(strip, 'channelbags', ()):
                    if any(f.as_pointer() == clicked.as_pointer() for f in bag.fcurves):
                        # Multiple action layers/strips have ambiguous evaluation.
                        if len(action.layers) != 1 or len(layer.strips) != 1:
                            raise ValueError('Layered animation is not supported yet')
                        return list(bag.fcurves)
    return list(getattr(action, 'fcurves', ())) or [clicked]


def compatible_hits(hits):
    """Allow one scalar or one property's location axes at one exact frame."""
    if not hits:
        return False
    first, key = hits[0]
    if any(abs(k.co.x-key.co.x) > EPS for f,k in hits):
        return False
    if len(hits) == 1:
        return True
    same_slot = {f.as_pointer() for f in channel_curves(first)}
    return bool(vector_kind(first)) and all(vector_kind(f)==vector_kind(first) and f.data_path == first.data_path
        and f.as_pointer() in same_slot for f,k in hits)


def target_keys(clicked, frame):
    curves = channel_curves(clicked) if vector_kind(clicked) else [clicked]
    targets = []
    for f in curves:
        if f.data_path != clicked.data_path or not editable_curve(f):
            continue
        if vector_kind(clicked) and not 0 <= f.array_index < 3:
            continue
        for k in f.keyframe_points:
            if abs(k.co.x-frame) < EPS:
                targets.append((f,k))
                break
    return sorted(targets, key=lambda pair: pair[0].array_index)


def mapping_supported(context, curve):
    # Active NLA can remap both displayed time and values. Be conservative.
    owners = list(getattr(context, 'selected_editable_objects', ()) or ())
    if getattr(context, 'active_object', None) not in owners:
        owners.append(getattr(context, 'active_object', None))
    for obj in owners:
        for owner in (obj, getattr(obj, 'data', None), getattr(getattr(obj, 'data', None), 'shape_keys', None)):
            ad = getattr(owner, 'animation_data', None)
            if ad and ad.action == curve.id_data:
                if ad.use_tweak_mode or (ad.use_nla and len(ad.nla_tracks)):
                    return False
    return True


def pick(context, event, *, rows=None):
    """No guessed Dope Sheet row heights; native clickselect resolves filtering."""
    curves = list(context.visible_fcurves or ())
    if context.area.type == 'GRAPH_EDITOR':
        hits = []
        for f in curves:
            if not editable_curve(f) or not mapping_supported(context, f):
                continue
            scale = 180/math.pi if angular(f) else 1
            for k in f.keyframe_points:
                x,y = context.region.view2d.view_to_region(k.co.x, k.co.y*scale, clip=False)
                d = (x-event.mouse_region_x)**2+(y-event.mouse_region_y)**2
                if d < (10*context.preferences.system.ui_scale)**2:
                    hits.append((d,f,k))
        if not hits:
            return []
        hits.sort(key=lambda h:h[0])
        # Reject coincident, unrelated keys rather than choosing arbitrarily.
        return [(f,k) for d,f,k in hits if abs(d-hits[0][0]) < 0.1]
    # Keep marker strip input in native hands.
    if getattr(context.space_data, 'show_markers', False) and event.mouse_region_y < 24*context.preferences.system.ui_scale:
        return None
    from . import channel_tree
    if not channel_tree.supported(context):
        return None
    row = channel_tree.probe(context,event)
    if rows is not None:
        rows.append(row)
    return row['hits']






class MODEST_OT_key_values(bpy.types.Operator):
    bl_idname = 'modest.key_values'
    bl_label = ''  # Native dialog has no header; the feature name stays in preferences.
    bl_description = 'Edit values and relocate existing keys; the playhead stays put'
    bl_options = {'UNDO'}
    binding_owner: StringProperty(default='modest.popup.v1', options={'HIDDEN'})

    distances: FloatVectorProperty(size=3, name='Location', subtype='TRANSLATION', unit='LENGTH', precision=5, update=preview_changed)
    rotations: FloatVectorProperty(size=3, name='Rotation', subtype='EULER', unit='ROTATION', precision=4, update=preview_changed)
    scales: FloatVectorProperty(size=3, name='Scale', default=(1,1,1), precision=5, update=preview_changed)
    keyed: BoolVectorProperty(size=9,name='Keyed Axes',description='Include a new key on this axis; Cancel removes preview additions',update=preview_changed)
    angle: FloatProperty(name='Angle', subtype='ANGLE', unit='ROTATION', precision=4, update=preview_changed)
    value: FloatProperty(name='Value', precision=5, update=preview_changed)
    frame: IntProperty(name='Frame', description='Move these keys to a whole frame; leave the playhead where it is', step=1, update=frame_changed)
    frame_ready: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    frame_dirty: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        from . import graph
        prefs = context.preferences.addons.get(__package__)
        popup = prefs.preferences.key_popup if prefs else graph._popup_enabled
        tree = prefs.preferences.channel_tree if prefs else graph._tree_enabled
        return animation_window(context) and (popup or (tree and context.area.type=='DOPESHEET_EDITOR'))

    def invoke(self, context, event):
        self._session=None
        self._model=None
        self._preview_error=''
        self._focus_requested=None
        self._focus_alive=False
        try:
            rows = []
            hits = pick(context,event,rows=rows)
            if hits is None:
                return {'PASS_THROUGH'}
            if not hits:
                from . import graph, channel_tree
                if graph._tree_enabled and context.area.type=='DOPESHEET_EDITOR':
                    channel_tree.toggle(context,event,row=rows[0] if rows else None)
                return {'FINISHED'}  # Consume empty double-click; do not lock channels.
            from . import graph
            if not graph._popup_enabled:
                return {'PASS_THROUGH'}
            f,k = hits[0]
            if not editable_curve(f) or not mapping_supported(context,f):
                self.report({'INFO'}, 'Locked, modified or NLA-mapped keys are not supported yet')
                return {'FINISHED'}
            if vector_kind(f) or len(hits)>1:
                from .transform_edit import build_model
                self._model=build_model(hits,context,event)
                if self._model is None:
                    return {'FINISHED'}  # Mixed objects/properties: intentionally do nothing.
            elif not compatible_hits(hits):
                return {'FINISHED'}
            self._kind = 'TRANSFORMS' if self._model else ('ANGLE' if angular(f) else 'VALUE')
            self._path = f.data_path
            self._targets = target_keys(f, k.co.x)
            self._records = capture(self._targets)
            self.frame_ready = False
            self.frame_dirty = False
            self._frame = float(k.co.x)
            self.frame = round(k.co.x)
            self.frame_ready = True
            self._present = {curve.array_index for curve,key in self._targets}
            self._scene = context.scene
            self._enabled_at_invoke = True
            if self._model:
                masks=[False]*9
                vectors={'distances':[0.0]*3,'rotations':[0.0]*3,'scales':[1.0]*3}
                for entry in self._model['entries']:
                    masks[entry['slot']]=entry['original_key']
                    vectors[entry['prop']][entry['index']]=entry['value']
                for prop,vals in vectors.items():setattr(self,prop,vals)
                self.keyed=masks
            elif self._kind in {'LOCATION','ROTATION','SCALE'}:
                vals=[1.0 if self._kind=='SCALE' else 0.0]*3
                for curve,key in self._targets:
                    vals[curve.array_index]=key.co.y
                setattr(self,{'LOCATION':'distances','ROTATION':'rotations','SCALE':'scales'}[self._kind],vals)
            elif self._kind == 'ANGLE':
                self.angle=k.co.y
            else:
                self.value=k.co.y
            self._session = preview.begin(self._targets, context, model=self._model)
            self._focus_token=str(self.as_pointer())
            self._focus_alive=True
            _focus_owners[self._focus_token]=self
            status=centered_dialog(context,self,event)
            # Add after the popup so this one-shot handler receives initial Tab
            # before the popup's normal UI handler. It never synthesizes input.
            bpy.ops.modest.popup_focus('INVOKE_DEFAULT',token=self._focus_token)
            return status
        except (ReferenceError,ValueError,RuntimeError) as exc:
            self.cancel(context)
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}

    def draw(self,context):
        self._popup_region=getattr(context,'region_popup',None) or context.region
        request=getattr(self,'_focus_requested',None)
        focused=False
        col=self.layout.column(align=True)
        if self._model:
            for kind,path,prop,base in self._model['groups']:
                col.label(text={'LOCATION':'Location','ROTATION':'Rotation','SCALE':'Scale'}[kind])
                for entry in (e for e in self._model['entries'] if e['path']==path):
                    slot=entry['slot'];axis=entry['index']
                    row=col.row(align=True)
                    number=row.row(align=True)
                    number.enabled=self.keyed[slot] and entry['editable']
                    if number.enabled and request=='FIRST' and not focused:
                        number.activate_init=True;focused=True
                    number.prop(self,prop,index=axis,text='XYZ'[axis])
                    diamond=row.row(align=True)
                    diamond.enabled=entry['editable'] and not entry['original_key']
                    diamond.prop(self,'keyed',index=slot,text='',icon='KEYFRAME_HLT' if self.keyed[slot] else 'KEYFRAME',toggle=True,emboss=False)
        elif self._kind in {'LOCATION','ROTATION','SCALE'}:
            for index,axis in enumerate('XYZ'):
                row=col.row()
                row.enabled=index in self._present
                if row.enabled and request=='FIRST' and not focused:
                    row.activate_init=True
                    focused=True
                row.prop(self,{'LOCATION':'distances','ROTATION':'rotations','SCALE':'scales'}[self._kind],index=index,text=axis if row.enabled else axis+' (not keyed)')
        else:
            col.label(text=self._path)
            row=col.row()
            row.activate_init=request=='FIRST'
            row.prop(self,'angle' if self._kind == 'ANGLE' else 'value')
        col.separator()
        row=col.row();row.activate_init=request=='FRAME'
        row.prop(self,'frame',text='Move to Frame')
        self._focus_requested=None
        if getattr(self,'_preview_error',''):
            row=col.row();row.alert=True
            row.label(text=self._preview_error,icon='ERROR')

    def check(self,context):
        # Dialog edits call Operator.check on the running operator instance.
        # RNA property-update callbacks may receive an OperatorProperties wrapper
        # that cannot see Python state stored by invoke() (_session/_kind).
        preview_changed(self,context)
        return True

    def pending_values(self):
        if self._model:
            return [(self.keyed[e['slot']],getattr(self,e['prop'])[e['index']]) for e in self._model['entries']]
        if self._kind in {'LOCATION','ROTATION','SCALE'}:
            values=getattr(self,{'LOCATION':'distances','ROTATION':'rotations','SCALE':'scales'}[self._kind])
            return [values[f.array_index] for f,source in self._session.specs]
        return [self.angle if self._kind == 'ANGLE' else self.value]

    def cancel(self,context):
        self.finish_focus()
        session=getattr(self,'_session',None)
        if session:
            try:
                session.close()
            except (ReferenceError,ValueError,RuntimeError) as exc:
                self.report({'WARNING'},str(exc))

    def finish_focus(self):
        self._focus_alive=False
        _focus_owners.pop(getattr(self,'_focus_token',''),None)

    def execute(self,context):
        if not getattr(self,'_session',None):
            return {'CANCELLED'}
        addon=context.preferences.addons.get(__package__)
        if addon and not addon.preferences.key_popup:
            self.cancel(context)
            return {'CANCELLED'}
        try:
            self._session.preview(dialog_frame(self),self.pending_values())
            self._session.close(commit=True)
            self.finish_focus()
            return {'FINISHED'}
        except (ReferenceError,ValueError,RuntimeError) as exc:
            self.cancel(context)
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}
