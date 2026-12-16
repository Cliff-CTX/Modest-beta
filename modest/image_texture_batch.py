"""Batch Image Texture settings for a PME popup in the Shader Editor."""

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, FloatProperty


_KEEP = 'KEEP'
_EXTENSION = [
    (_KEEP, 'Mixed / unchanged', 'Leave each node as it is'),
    ('REPEAT', 'Repeat', ''), ('EXTEND', 'Extend', ''),
    ('CLIP', 'Clip', ''), ('MIRROR', 'Mirror', ''),
]
_PROJECTION = [
    (_KEEP, 'Mixed / unchanged', 'Leave each node as it is'),
    ('FLAT', 'Flat', ''), ('BOX', 'Box', ''),
    ('SPHERE', 'Sphere', ''), ('TUBE', 'Tube', ''),
]
_INTERPOLATION = [
    (_KEEP, 'Mixed / unchanged', 'Leave each node as it is'),
    ('Linear', 'Linear', ''), ('Closest', 'Closest', ''),
    ('Cubic', 'Cubic', ''), ('Smart', 'Smart', ''),
]
_SOURCE = [
    (_KEEP, 'Unchanged', 'Leave each image datablock as it is'),
    ('FILE', 'Single Image', ''), ('SEQUENCE', 'Image Sequence', ''),
    ('MOVIE', 'Movie', ''), ('TILED', 'UDIM Tiles', ''),
]


def _current_material(context):
    space = context.space_data
    if space.type != 'NODE_EDITOR' or space.tree_type != 'ShaderNodeTree' or space.shader_type != 'OBJECT':
        return None
    if isinstance(space.id, bpy.types.Material):
        return space.id
    obj = context.object
    return obj.active_material if obj else None


def _targets(context):
    material = _current_material(context)
    if material is None or not material.use_nodes or material.node_tree is None:
        return (), '', 'No node-based material in the Shader Editor'
    tree = material.node_tree
    edit_tree = context.space_data.edit_tree or tree
    selected = tuple(n for n in edit_tree.nodes if n.select and n.bl_idname == 'ShaderNodeTexImage')
    if selected:
        scope = 'Selected nodes' if edit_tree == tree else 'Selected nodes in group ' + edit_tree.name
        return selected, scope, ''

    outputs = [n for n in tree.nodes if n.bl_idname == 'ShaderNodeOutputMaterial'
               and n.is_active_output]
    if not outputs:
        return (), '', 'The material has no active Material Output'
    incoming = {}
    for link in tree.links:
        if link.is_valid and not link.is_muted:
            incoming.setdefault(link.to_node.as_pointer(), []).append(link.from_node)
    found = {}
    visited = set()
    stack = list(outputs)
    while stack:
        node = stack.pop()
        pointer = node.as_pointer()
        if pointer in visited:
            continue
        visited.add(pointer)
        if node.bl_idname == 'ShaderNodeTexImage':
            found[pointer] = node
        # Node-group internals are deliberately outside the material-wide scope.
        stack.extend(incoming.get(pointer, ()))
    nodes = tuple(n for n in tree.nodes if n.as_pointer() in found)
    return nodes, 'Connected nodes in ' + material.name, ''


def _common(nodes, attr):
    values = {getattr(node, attr) for node in nodes}
    return values.pop() if len(values) == 1 else _KEEP


def _blend_changed(self, context):
    self.set_box_blend = True


class MODEST_OT_batch_image_textures(bpy.types.Operator):
    bl_idname = 'modest.batch_image_textures'
    bl_label = 'Image Texture Settings'
    bl_description = 'Edit selected Image Texture nodes, or connected nodes in the current material'
    bl_options = {'REGISTER', 'UNDO'}

    extension: EnumProperty(name='Extension', items=_EXTENSION, default=_KEEP)
    projection: EnumProperty(name='Projection', items=_PROJECTION, default=_KEEP)
    interpolation: EnumProperty(name='Interpolation', items=_INTERPOLATION, default=_KEEP)
    box_blend: FloatProperty(name='Box Blend', min=0.0, max=1.0, subtype='FACTOR',
                             update=_blend_changed)
    set_box_blend: BoolProperty(name='Set', default=False,
                                 description='Apply Box Blend to every target node')
    image_source: EnumProperty(name='Source', items=_SOURCE, default=_KEEP)
    show_image_source: BoolProperty(name='Image Source', default=False,
                                    options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.type == 'NODE_EDITOR'
                    and _current_material(context))

    def invoke(self, context, event):
        nodes, scope, error = _targets(context)
        if error or not nodes:
            self.report({'WARNING'}, error or 'No Image Texture nodes in scope')
            return {'CANCELLED'}
        self._target_pointers = tuple(n.as_pointer() for n in nodes)
        self._scope = scope
        self.extension = _common(nodes, 'extension')
        self.projection = _common(nodes, 'projection')
        self.interpolation = _common(nodes, 'interpolation')
        blends = {n.projection_blend for n in nodes}
        self._blend_mixed = len(blends) != 1
        self.box_blend = next(iter(blends)) if len(blends) == 1 else 0.0
        self.set_box_blend = False
        images = {n.image.as_pointer(): n.image for n in nodes if n.image}
        self._image_count = len(images)
        self._shared_image_count = sum(image.users > 1 for image in images.values())
        token = self.as_pointer()
        _dialogs.add(token)
        try:
            status = context.window_manager.invoke_props_dialog(self, width=430, confirm_text='Apply')
        except Exception:
            _dialogs.discard(token)
            raise
        if 'RUNNING_MODAL' not in status:
            _dialogs.discard(token)
        return status

    def draw(self, context):
        layout = self.layout
        layout.label(text=f'{self._scope}: {len(self._target_pointers)} image nodes')
        if self._scope.startswith('Selected nodes in group '):
            layout.label(text='This group may be used by other materials', icon='INFO')
        layout.prop(self, 'extension')
        layout.prop(self, 'projection')
        row = layout.row(align=True)
        row.prop(self, 'box_blend')
        row.prop(self, 'set_box_blend', text='Set')
        if self._blend_mixed and not self.set_box_blend:
            layout.label(text='Box Blend is mixed; leave Set off to preserve values')
        layout.prop(self, 'interpolation')

        layout.prop(self, 'show_image_source', text='Image Source',
                    icon='TRIA_DOWN' if self.show_image_source else 'TRIA_RIGHT',
                    toggle=True, emboss=False)
        if self.show_image_source:
            box = layout.box()
            box.label(text=f'{self._image_count} images; {self._shared_image_count} have multiple users')
            box.label(text='Changing a shared image also affects nodes outside this scope')
            box.prop(self, 'image_source')

    def execute(self, context):
        _dialogs.discard(self.as_pointer())
        nodes, _, error = _targets(context)
        if error or not nodes:
            self.report({'WARNING'}, error or 'No Image Texture nodes in scope')
            return {'CANCELLED'}
        expected = getattr(self, '_target_pointers', None)
        if expected is not None and tuple(n.as_pointer() for n in nodes) != expected:
            self.report({'WARNING'}, 'Image node scope changed; reopen the popup')
            return {'CANCELLED'}
        if any(not node.id_data.is_editable for node in nodes):
            self.report({'WARNING'}, 'A target node tree is linked or read-only')
            return {'CANCELLED'}
        images = {n.image.as_pointer(): n.image for n in nodes if n.image}
        if self.image_source != _KEEP:
            for image in images.values():
                if image.source == self.image_source:
                    continue
                if not image.is_editable or image.source not in {'FILE', 'SEQUENCE', 'MOVIE', 'TILED'}:
                    self.report({'WARNING'}, 'An image source is linked or cannot be converted in this popup')
                    return {'CANCELLED'}
                if not image.filepath:
                    self.report({'WARNING'}, 'An image has no file path for a source change')
                    return {'CANCELLED'}
        applied = []
        try:
            for node in nodes:
                for attr in ('extension', 'projection', 'interpolation'):
                    value = getattr(self, attr)
                    if value != _KEEP and getattr(node, attr) != value:
                        applied.append((node, attr, getattr(node, attr)))
                        setattr(node, attr, value)
                if self.set_box_blend and node.projection_blend != self.box_blend:
                    applied.append((node, 'projection_blend', node.projection_blend))
                    node.projection_blend = self.box_blend
            if self.image_source != _KEEP:
                for image in images.values():
                    if image.source != self.image_source:
                        applied.append((image, 'source', image.source))
                        image.source = self.image_source
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            failed = 0
            for owner, attr, old in reversed(applied):
                try:
                    setattr(owner, attr, old)
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    failed += 1
            detail = f'; {failed} values could not be restored' if failed else ''
            self.report({'ERROR'}, f'Batch failed: {exc}{detail}')
            return {'CANCELLED'}
        self.report({'INFO'}, f'Updated {len(applied)} settings')
        return {'FINISHED'}


    def cancel(self, context):
        _dialogs.discard(self.as_pointer())


_dialogs = set()


@persistent
def _before_load(_):
    _dialogs.clear()


def register():
    bpy.utils.register_class(MODEST_OT_batch_image_textures)
    if _before_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_before_load)


def unregister():
    _dialogs.clear()
    if _before_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_before_load)
    bpy.utils.unregister_class(MODEST_OT_batch_image_textures)


def open_popup():
    """Open the Modest-owned Image Texture batch operator from PME."""
    return bpy.ops.modest.batch_image_textures('INVOKE_DEFAULT')
