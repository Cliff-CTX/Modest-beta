"""Reversible transform-key creation, including single-object summaries."""
import bpy
from . import keyframe_preview as k

GROUPS=(('LOCATION','location','distances',0),('ROTATION','rotation_euler','rotations',3),('SCALE','scale','scales',6))


def channelbag(curve):
    action=curve.id_data
    if len(action.layers)!=1 or len(action.layers[0].strips)!=1:
        raise ValueError('Layered animation is not supported yet')
    for bag in action.layers[0].strips[0].channelbags:
        if any(f.as_pointer()==curve.as_pointer() for f in bag.fcurves):
            return bag
    raise ValueError('Could not resolve the action slot')


def owners_for(curve):
    bag=channelbag(curve)
    return [obj for obj in bpy.data.objects if obj.animation_data
        and obj.animation_data.action==curve.id_data and obj.animation_data.action_slot
        and obj.animation_data.action_slot.handle==bag.slot_handle]


def build_model(hits,context,event=None):
    if not hits:
        return None
    first,key=hits[0]
    owners=owners_for(first)
    if len(owners)!=1:
        return None
    owner=owners[0]
    bag=channelbag(first)
    same={f.as_pointer() for f in bag.fcurves}
    frame=float(key.co.x)
    if any(f.as_pointer() not in same or abs(point.co.x-frame)>k.EPS for f,point in hits):
        return None
    paths={f.data_path for f,point in hits}
    summary=len(paths)>1
    if event and context.area.type=='DOPESHEET_EDITOR' and context.space_data.dopesheet.show_summary:
        view_y=context.region.view2d.region_to_view(event.mouse_region_x,event.mouse_region_y)[1]
        # Summary is the first data row, independent of vertical scroll position.
        summary=summary or (-24*context.preferences.system.ui_scale<=view_y<=0)
    if summary:
        if not paths <= {'location','rotation_euler','scale'}:
            return None
        groups=list(GROUPS)
    else:
        kind=k.vector_kind(first)
        if kind is None:
            return None
        prototype=next(g for g in GROUPS if g[0]==kind)
        groups=[(kind,first.data_path,prototype[2],prototype[3])]
    entries=[]
    for kind,path,prop,base in groups:
        raw=owner.path_resolve(path)
        for axis in range(3):
            curve=bag.fcurves.find(path,index=axis)
            point=next((p for p in curve.keyframe_points if abs(p.co.x-frame)<k.EPS),None) if curve else None
            driver=any(f.data_path==path and f.array_index==axis for f in owner.animation_data.drivers)
            editable=not driver and (not curve or k.editable_curve(curve))
            if path=='rotation_euler' and owner.rotation_mode in {'QUATERNION','AXIS_ANGLE'}:
                editable=False
            value=curve.evaluate(frame) if curve else raw[axis]
            entries.append({'path':path,'index':axis,'slot':base+axis,'kind':kind,'prop':prop,
                'original_key':point is not None,'editable':editable,
                'value':float(point.co.y if point else value),'curve':curve})
    if any(not e['editable'] and e['original_key'] for e in entries):
        raise ValueError('This transform group includes a locked or modified keyed channel')
    return {'owner':owner,'bag':bag,'frame':frame,'groups':groups,'entries':entries,'summary':summary}


# Compatibility for callers that created transform previews directly.
from .keyframe_preview import TransformSession
