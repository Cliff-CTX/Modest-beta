"""PME drawing and actions bundled with Modest."""

import bpy
import json
from mathutils import Vector


def draw_modifier_settings(layout, modifier):
    box = layout.box()
    skip = {'rna_type', 'type', 'name', 'show_expanded', 'show_viewport', 'show_render'}
    for prop in modifier.bl_rna.properties:
        if (prop.identifier not in skip and not prop.is_readonly and not prop.is_hidden
                and prop.type in {'BOOLEAN', 'INT', 'FLOAT', 'STRING', 'ENUM', 'POINTER'}):
            box.prop(modifier, prop.identifier, text=prop.name)
    try:
        keys = modifier.keys()
    except TypeError:
        keys = ()
    for key in keys:
        if not key.startswith('_'):
            try:
                box.prop(modifier, '[%s]' % json.dumps(key), text=key)
            except (TypeError, ValueError):
                pass


def draw_modifier_header(layout, context):
    obj = context.view_layer.objects.active
    if not obj:
        return
    modifiers = obj.modifiers
    row = layout.row()
    row.label(text=obj.name, icon='OBJECT_DATA')
    controls = row.row()
    controls.enabled = bool(modifiers)
    controls.operator('wm.pme_user_command_exec', text='Collapse All').cmd = helper_command('collapse_all_modifiers')
    visible = bool(modifiers) and all(m.show_viewport for m in modifiers)
    controls.operator('wm.pme_user_command_exec_undo',
        text='Hide in Viewport' if visible else 'Show in Viewport',
        icon='RESTRICT_VIEW_ON' if visible else 'RESTRICT_VIEW_OFF').cmd = helper_command('toggle_modifiers_viewport')


def draw_modifier_stack(layout, context):
    obj = context.view_layer.objects.active
    if not obj:
        return
    if not obj.modifiers:
        layout.label(text='No modifiers', icon='MODIFIER')
    for modifier in obj.modifiers:
        row = layout.row(align=True)
        path = 'object.modifiers[%s].show_expanded' % json.dumps(modifier.name)
        row.operator('wm.context_toggle', text='',
            icon='TRIA_DOWN' if modifier.show_expanded else 'TRIA_RIGHT',
            emboss=False).data_path = path
        row.operator('wm.context_toggle', text=modifier.name, emboss=False).data_path = path
        row.prop(modifier, 'show_viewport', text='', icon='RESTRICT_VIEW_ON' if modifier.show_viewport else 'RESTRICT_VIEW_OFF')
        row.prop(modifier, 'show_render', text='', icon='RESTRICT_RENDER_ON' if modifier.show_render else 'RESTRICT_RENDER_OFF')
        row.operator('object.modifier_move_up', text='', icon='TRIA_UP').modifier = modifier.name
        row.operator('object.modifier_move_down', text='', icon='TRIA_DOWN').modifier = modifier.name
        row.operator('object.modifier_remove', text='', icon='X').modifier = modifier.name
        if modifier.show_expanded:
            draw_modifier_settings(layout, modifier)


def helper_command(name):
    """PME command string used by buttons drawn from this module."""
    return "from %s import pme_workflow_helpers as h; h.%s(C)" % (__package__, name)


def collapse_all_modifiers(context):
    obj = context.view_layer.objects.active
    if obj:
        for modifier in obj.modifiers:
            modifier.show_expanded = False


def toggle_modifiers_viewport(context):
    obj = context.view_layer.objects.active
    if obj:
        visible = not all(modifier.show_viewport for modifier in obj.modifiers)
        for modifier in obj.modifiers:
            modifier.show_viewport = visible


def apply_all_modifiers(context):
    obj = context.view_layer.objects.active
    if not obj:
        return
    apply = bpy.ops.object.apply_all_modifiers
    try:
        apply.get_rna_type()
    except KeyError:
        raise RuntimeError('Enable Modifier Tools to use Apply All Modifiers') from None
    mode = obj.mode
    if mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        if not apply.poll():
            return
        original = obj.data
        stack = tuple(m.as_pointer() for m in obj.modifiers)
        private = None
        if stack and original and original.users > 1:
            private = original.copy()
            obj.data = private
        try:
            return apply()
        finally:
            # Modifier Tools also returns FINISHED when every apply failed.
            if private is not None and tuple(m.as_pointer() for m in obj.modifiers) == stack:
                obj.data = original
                if private.users == 0:
                    bpy.data.batch_remove(ids=(private,))
    finally:
        if mode != 'OBJECT' and context.view_layer.objects.active == obj:
            bpy.ops.object.mode_set(mode=mode)


def delete_all_modifiers(context):
    obj = context.view_layer.objects.active
    if obj:
        for modifier in list(obj.modifiers):
            obj.modifiers.remove(modifier)


def origin_to_selection(context):
    obj = context.view_layer.objects.active
    if not obj:
        return
    cursor = context.scene.cursor
    old_location = cursor.location.copy()
    mode = obj.mode
    try:
        bpy.ops.view3d.snap_cursor_to_selected()
        if mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.object.origin_set(type='ORIGIN_CURSOR')
    finally:
        cursor.location = old_location
        if mode != 'OBJECT' and context.view_layer.objects.active == obj:
            bpy.ops.object.mode_set(mode=mode)


def origin_to_bottom(context):
    active = context.view_layer.objects.active
    if not active:
        return
    objects = list(context.selected_objects)
    cursor = context.scene.cursor
    old_location = cursor.location.copy()
    mode = active.mode
    try:
        if mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj in objects:
            for selected in objects:
                selected.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
            bounds = [Vector(v) for v in obj.bound_box]
            cursor.location = obj.matrix_world @ Vector((
                (min(v.x for v in bounds) + max(v.x for v in bounds)) * 0.5,
                (min(v.y for v in bounds) + max(v.y for v in bounds)) * 0.5,
                min(v.z for v in bounds)))
            bpy.ops.object.origin_set(type='ORIGIN_CURSOR')
    finally:
        cursor.location = old_location
        for obj in objects:
            obj.select_set(True)
        context.view_layer.objects.active = active
        if mode != 'OBJECT' and context.view_layer.objects.active == active:
            bpy.ops.object.mode_set(mode=mode)


def refresh_rendered_view(context):
    """Reload external images, then rebuild the current viewport's render shading."""
    for image in bpy.data.images:
        if (image.source in {'FILE', 'TILED'} and not image.packed_file
                and image.filepath and not image.is_dirty):
            try:
                image.reload()
            except RuntimeError:
                # A missing or temporarily unavailable file should not block the view.
                pass
    shading = context.space_data.shading
    shading.type = 'SOLID'
    shading.type = 'RENDERED'


def properties_tab_available(context, tab):
    """Enable object tabs only when the Properties editor has suitable data."""
    space = context.space_data
    pinned = space.pin_id if space.use_pin_id else None
    obj = pinned if isinstance(pinned, bpy.types.Object) else (None if pinned else context.object)
    if tab in {'RENDER', 'OUTPUT', 'VIEW_LAYER', 'WORLD'}:
        return context.scene is not None
    if tab == 'CONSTRAINT':
        return obj is not None
    if tab == 'DATA':
        return obj is not None and obj.data is not None
    if tab == 'PARTICLES':
        return obj is not None and obj.type == 'MESH'
    if tab == 'MODIFIER':
        return obj is not None and obj.type in {
            'MESH', 'CURVE', 'SURFACE', 'FONT', 'LATTICE', 'CURVES',
            'GREASEPENCIL', 'POINTCLOUD', 'VOLUME'}
    return False


def open_matalogue_materials(context):
    """Find Matalogue's shader Materials panel, including after a class rename."""
    panel = getattr(bpy.types, 'MATALOGUE_PT_shader_materials', None)
    if panel is None:
        matches = [cls for cls in bpy.types.Panel.__subclasses__()
                   if cls.__module__.startswith('bl_ext.blender_org.matalogue')
                   and getattr(cls, 'bl_label', None) == 'Materials'
                   and getattr(cls, 'bl_space_type', None) == 'NODE_EDITOR'
                   and getattr(cls, 'bl_region_type', None) == 'UI']
        panel = matches[0] if len(matches) == 1 else None
    if panel is None:
        bpy.ops.pme.message_box(title='Matalogue unavailable',
            message='Could not find the Matalogue shader Materials panel.', icon='ERROR')
        return
    bpy.ops.pme.popup_panel('INVOKE_DEFAULT', panel=panel.__name__,
                            frame=True, header=True, center=False)
