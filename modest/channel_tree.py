"""Native Dope Sheet row picking and an independent subtree disclosure feature."""
import bpy
import time
from types import SimpleNamespace


def action_bags():
    for action in bpy.data.actions:
        if getattr(action, 'is_action_layered', False):
            for layer in action.layers:
                for strip in layer.strips:
                    for bag in getattr(strip, 'channelbags', ()):
                        yield action, bag


def all_curves():
    curves = {f.as_pointer(): f for action, bag in action_bags() for f in bag.fcurves}
    for action in bpy.data.actions:
        if not getattr(action, 'is_action_layered', False):
            for f in getattr(action, 'fcurves', ()):
                curves[f.as_pointer()] = f
    return list(curves.values())


def supported(context):
    return (context.area and context.area.type == 'DOPESHEET_EDITOR'
        and context.region and context.region.type == 'WINDOW'
        and context.space_data.mode in {'DOPESHEET', 'ACTION', 'TIMELINE'})


def probe(context, event, *, frame=None, channel=False):
    """Let native clickselect identify the row, restoring selection afterward.

    Include collapsed curves in the snapshot: the native summary picker can
    select their keys even though context.visible_fcurves omits their rows.
    """
    curves = all_curves()
    groups = {g.as_pointer(): g for a,b in action_bags() for g in b.groups}
    for a in bpy.data.actions:
        if not getattr(a, 'is_action_layered', False):
            groups.update({g.as_pointer(): g for g in a.groups})
    groups = list(groups.values())
    slots = [s for a in bpy.data.actions for s in getattr(a, 'slots', ())]
    keys = [(k, k.select_control_point, k.select_left_handle, k.select_right_handle)
            for f in curves for k in f.keyframe_points]
    selections = [(x, x.select) for x in curves + groups + slots]
    active_slots = [(a, a.slots.active) for a in bpy.data.actions if len(a.slots)]
    objects = [(o, o.select_get()) for o in context.view_layer.objects]
    active_object = context.view_layer.objects.active
    grease = list(getattr(bpy.data, 'grease_pencils', ()))
    grease_layers = [layer for data in grease for layer in data.layers]
    grease_selection = [(item,item.select) for layer in grease_layers
                        for item in [layer,*layer.frames]]
    grease_active = [(data,data.layers.active) for data in grease]
    try:
        for k,c,l,r in keys:
            if c or l or r:
                k.select_control_point = k.select_left_handle = k.select_right_handle = False
        for item,_ in selections:
            item.select = False
        for item,_ in grease_selection:
            item.select = False
        x = event.mouse_region_x
        if frame is not None:
            x = context.region.view2d.view_to_region(frame, 0, clip=False)[0]
        bpy.ops.action.clickselect('EXEC_DEFAULT', False, mouse_x=x,
            mouse_y=event.mouse_region_y, extend=False, deselect_all=True,
            column=False, channel=channel, wait_to_deselect_others=False)
        return {'hits': [(f,k) for f in curves for k in f.keyframe_points if k.select_control_point],
                'groups': [g for g in groups if g.select],
                'slots': [s for s in slots if s.select],
                'leaves': [f for f in curves if f.select]}
    finally:
        for k,c,l,r in keys:
            if k.select_control_point != c: k.select_control_point = c
            if k.select_left_handle != l: k.select_left_handle = l
            if k.select_right_handle != r: k.select_right_handle = r
        for item,selected in selections:
            item.select = selected
        for item,selected in grease_selection:
            item.select = selected
        for data,layer in grease_active:
            data.layers.active = layer
        for action,slot in active_slots:
            action.slots.active = slot
        for ob,selected in objects:
            if ob.select_get() != selected:
                ob.select_set(selected)
        if context.view_layer.objects.active != active_object:
            context.view_layer.objects.active = active_object


def toggle_public_branch(row):
    if len(row['groups']) == 1:
        group = row['groups'][0]
        group.show_expanded = not group.show_expanded
        return True
    if len(row['slots']) == 1:
        slot = row['slots'][0]
        bags = [bag for action,bag in action_bags()
                if any(s == slot for s in action.slots) and bag.slot_handle == slot.handle]
        groups = [g for b in bags for g in b.groups]
        open_branch = not (slot.show_expanded and all(g.show_expanded for g in groups))
        slot.show_expanded = open_branch
        for group in groups:
            group.show_expanded = open_branch
        return True
    return False


def expand_filtered(context, open_branch):
    """Native operators handle the private object/action disclosure flags."""
    operation = bpy.ops.anim.channels_expand if open_branch else bpy.ops.anim.channels_collapse
    # Expansion reveals another level per call; collapsed descendants are not
    # initially present in the native visible channel list.
    for _ in range(8 if open_branch else 1):
        operation('EXEC_DEFAULT', False, all=True)


def root_has_children(context,event,target,frame):
    """Probe below a header; do not infer rows from guessed row heights."""
    limit=round(120*context.preferences.system.ui_scale)
    deadline = time.monotonic() + 0.2
    for delta in range(4,max(8,limit),4):
        if time.monotonic() >= deadline:
            return None  # Unknown: caller must leave disclosure unchanged.
        y=event.mouse_region_y-delta
        if y<0:
            break
        lower=probe(context,SimpleNamespace(mouse_region_x=event.mouse_region_x,
                    mouse_region_y=y),frame=frame,channel=True)
        ids={f.as_pointer() for f,k in lower['hits']}
        if lower['groups']:
            ids={f.as_pointer() for g in lower['groups'] for f in g.channels}
        elif lower['leaves']:
            ids={f.as_pointer() for f in lower['leaves']}
        elif lower['slots']:
            ids={f.as_pointer() for action,bag in action_bags()
                 if any(s in lower['slots'] for s in action.slots if s.handle==bag.slot_handle)
                 for f in bag.fcurves}
        if ids and ids.issubset(target):
            if lower['groups'] or lower['slots'] or lower['leaves'] or ids!=target:
                return True
        elif ids:
            return False
    return False


def toggle(context, event, row=None):
    if not supported(context):
        return False
    row = row or probe(context, event)
    if toggle_public_branch(row):
        context.area.tag_redraw()
        return True
    if row['leaves']:
        return False
    # Summary and object/action header rows have no public selected-row RNA.
    # Probe an existing key column to obtain the complete native branch membership.
    frames = sorted({float(k.co.x) for f in all_curves() for k in f.keyframe_points},
                    key=lambda f: abs(f-context.scene.frame_current))
    deadline = time.monotonic() + 0.2
    for frame in frames[:32]:
        if time.monotonic() >= deadline:
            return False
        branch = probe(context,event,frame=frame,channel=True)
        if branch['hits']:
            break
    else:
        return False
    if toggle_public_branch(branch):
        context.area.tag_redraw()
        return True
    if branch['leaves']:
        return False
    target = {f.as_pointer() for f,k in branch['hits']}
    bags=[b for a,b in action_bags() if any(f.as_pointer() in target for f in b.fcurves)]
    groups=[g for b in bags for g in b.groups if any(f.as_pointer() in target for f in g.channels)]
    slots=[s for a,b in action_bags() if b in bags for s in a.slots if s.handle==b.slot_handle]
    children = root_has_children(context,event,target,frame)
    if children is None:
        return False
    fully_open=(all(g.show_expanded for g in groups)
                and all(s.show_expanded for s in slots)
                and children)
    open_branch = not fully_open
    owners = []
    for ob in context.view_layer.objects:
        ad = ob.animation_data
        if not ad or not ad.action:
            continue
        bags = [b for a,b in action_bags() if a == ad.action
                and b.slot_handle == ad.action_slot_handle]
        member = {f.as_pointer() for b in bags for f in b.fcurves}
        if not bags and not getattr(ad.action,'is_action_layered',False):
            member = {f.as_pointer() for f in ad.action.fcurves}
        if target & member:
            owners.append(ob)
    ads = context.space_data.dopesheet
    summary = ads.show_expanded_summary
    old_selected_only = ads.show_only_selected
    selection=[(o,o.select_get()) for o in context.view_layer.objects]
    try:
        if len(owners) == 1 and context.space_data.mode != 'ACTION':
            for ob,_ in selection:
                ob.select_set(ob==owners[0])
            ads.show_only_selected=True
        elif len(owners) == 0:
            return False
        expand_filtered(context, open_branch)
    finally:
        ads.show_only_selected=old_selected_only
        for ob,selected in selection:
            if ob.select_get()!=selected:
                ob.select_set(selected)
        # Keep the clicked object/action header visible for the reverse gesture.
        ads.show_expanded_summary = summary
    context.area.tag_redraw()
    return True
