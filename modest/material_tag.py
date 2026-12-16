"""Modo Material Tag: global material choice, scoped face assignment, commit only."""
import bpy
from .window_observers import WindowObservers, is_passive
import bmesh
from bpy.app.handlers import persistent
from bpy.props import CollectionProperty, FloatVectorProperty, StringProperty

_enabled = False
_items = []
_registered = []
_dispatchers = {}
_last_material = ''
_dialogs = {}


def eligible(context):
    return (context.mode == 'OBJECT' or
            (context.mode == 'EDIT_MESH' and context.tool_settings.mesh_select_mode[2]))


def face_data(mesh, edit):
    if edit:
        bm = bmesh.from_edit_mesh(mesh)
        bm.verts.index_update()
        bm.faces.ensure_lookup_table()
        return bm.faces
    return mesh.polygons


def mesh_state(mesh, edit):
    faces = face_data(mesh, edit)
    return (tuple(m.as_pointer() if m else 0 for m in mesh.materials),
            tuple((tuple(v.index for v in f.verts) if edit else tuple(f.vertices),
                   f.material_index) for f in faces))


def object_slots(ob):
    return tuple((s.link, s.material.as_pointer() if s.material else 0) for s in ob.material_slots)


def collect_scope(context):
    """No selected faces anywhere in multi-edit means all faces everywhere."""
    edit = context.mode == 'EDIT_MESH'
    if not eligible(context):
        raise ValueError('Use Object Mode or mesh face-selection mode')
    source = context.objects_in_mode if edit else context.selected_objects
    objects = [ob for ob in source if ob.type == 'MESH']
    if not objects:
        raise ValueError('Select at least one mesh object')
    by_mesh = {}
    for ob in objects:
        by_mesh.setdefault(ob.data.as_pointer(), {'mesh': ob.data, 'objects': []})['objects'].append(ob)
    selected = {}
    for pointer, record in by_mesh.items():
        selected[pointer] = [i for i,f in enumerate(face_data(record['mesh'],edit)) if f.select and not f.hide] if edit else []
    any_selected = edit and any(selected.values())
    records = []
    scope_ids = {ob.as_pointer() for ob in objects}
    for pointer, record in by_mesh.items():
        mesh = record['mesh']
        indices = selected[pointer] if any_selected else [i for i, face in enumerate(face_data(mesh,edit)) if not edit or not face.hide]
        if not indices:
            continue
        if not mesh.is_editable or any(not ob.is_editable for ob in record['objects']):
            raise ValueError(f"'{mesh.name}' is read-only")
        external = [ob for ob in bpy.data.objects if ob.type == 'MESH' and ob.data == mesh
                    and ob.as_pointer() not in scope_ids]
        if external:
            raise ValueError(f"'{mesh.name}' is shared with an unselected object. Make it single-user first.")
        record.update(indices=tuple(indices), state=mesh_state(mesh,edit),
            slots=[(ob,object_slots(ob)) for ob in record['objects']])
        records.append(record)
    if not records:
        raise ValueError('There are no faces to assign')
    return {'edit':edit, 'all_faces':not any_selected, 'records':records,
            'scope_objects':tuple(sorted(ob.as_pointer() for ob in objects)),
            'objects':sum(len(r['objects']) for r in records),
            'faces':sum(len(r['indices']) for r in records)}


def scope_token(scope):
    return (scope['edit'],scope['all_faces'],scope['scope_objects'],tuple(sorted(
        (r['mesh'].as_pointer(),tuple(sorted(ob.as_pointer() for ob in r['objects'])),r['indices'])
        for r in scope['records'])))


def validate_scope(context,scope):
    if scope_token(collect_scope(context)) != scope_token(scope):
        raise ValueError('The selection changed; reopen Modo Material Tag')
    for record in scope['records']:
        if mesh_state(record['mesh'],scope['edit']) != record['state']:
            raise ValueError('The mesh or its materials changed; reopen Modo Material Tag')
        if any(object_slots(ob)!=state for ob,state in record['slots']):
            raise ValueError('Object material slots changed; reopen Modo Material Tag')


def create_material(name,color):
    name=name.strip()
    if not name:
        raise ValueError('Enter a name for the new material')
    if any(mat.name==name and mat.library is None for mat in bpy.data.materials):
        raise ValueError('That material already exists')
    mat=bpy.data.materials.new(name)
    try:
        rgba=(*color[:3],1.0)
        mat.diffuse_color=rgba
        if mat.node_tree is None:
            mat.use_nodes=True
        bsdf=next((n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
        if bsdf:
            bsdf.inputs['Base Color'].default_value=rgba
        return mat
    except Exception:
        if not mat.users:
            bpy.data.materials.remove(mat)
        raise


def compatible_slot(record,material):
    for index,mat in enumerate(record['mesh'].materials):
        if mat == material and all(ob.material_slots[index].material==material for ob in record['objects']):
            return index
    return None


def update_mesh(mesh,edit):
    if edit:
        bmesh.update_edit_mesh(mesh,loop_triangles=False,destructive=False)
    else:
        mesh.update()
    mesh.update_tag()


def assign_record(record,material,edit):
    mesh=record['mesh']
    index=compatible_slot(record,material)
    if index is None:
        index=len(mesh.materials)
        mesh.materials.append(material)
    faces=face_data(mesh,edit)
    for i in record['indices']:
        faces[i].material_index=index
    for ob in record['objects']:
        ob.active_material_index=index
    update_mesh(mesh,edit)


def apply(context,scope,*,material=None,name=None,color=(.8,.8,.8)):
    """Validate first, then assign all meshes; rollback any partial failure."""
    validate_scope(context,scope)
    if material is None and name is None:
        raise ValueError('Choose an existing material')
    if material is not None and material.as_pointer() not in {m.as_pointer() for m in bpy.data.materials}:
        raise ValueError('The selected material is no longer available')
    rollback=[]
    for record in scope['records']:
        faces=face_data(record['mesh'],scope['edit'])
        saved_indices=range(len(faces)) if not record['mesh'].materials else record['indices']
        rollback.append((record,len(record['mesh'].materials),
            [(i,faces[i].material_index) for i in saved_indices],
            [(ob,ob.active_material_index) for ob in record['objects']]))
    created=None
    fallback=None
    fallback_created=False
    try:
        if material is None:
            created=material=create_material(name,color)
        for record in scope['records']:
            mesh=record['mesh']
            if not mesh.materials and len(record['indices']) < len(face_data(mesh,scope['edit'])):
                if fallback is None:
                    # Reuse only an owned neutral material with unchanged shader settings.
                    fallback=next((m for m in bpy.data.materials if is_neutral_fallback(m)),None)
                    if fallback is None:
                        fallback=bpy.data.materials.new('Material')
                        fallback_created=True
                        fallback['modest_neutral_fallback']=True
                        fallback.diffuse_color=(.8,.8,.8,1)
                        fallback['modest_neutral_signature']=neutral_signature(fallback)
                mesh.materials.append(fallback)
                for face in face_data(mesh,scope['edit']):face.material_index=0
            assign_record(record,material,scope['edit'])
        context.view_layer.update()
        return material
    except Exception:
        for record,length,indices,active in rollback:
            mesh=record['mesh']
            faces=face_data(mesh,scope['edit'])
            for i,value in indices:
                faces[i].material_index=value
            if length==0:
                mesh.materials.clear()
            else:
                while len(mesh.materials)>length:
                    mesh.materials.pop(index=len(mesh.materials)-1)
            for ob,index in active:
                ob.active_material_index=index
            update_mesh(mesh,scope['edit'])
        if created and not created.users:
            bpy.data.materials.remove(created)
        if fallback_created and fallback and not fallback.users:
            bpy.data.materials.remove(fallback)
        context.view_layer.update()
        raise


def find_material(name):
    # name_full includes library identity, avoiding ambiguous linked names.
    return next((m for m in bpy.data.materials if m.name_full==name),None)


def select_polygons(context, material):
    """Preflight all matches before changing mode or selection."""
    if material is None:
        raise ValueError('Choose an existing material')
    edit = context.mode == 'EDIT_MESH'
    source = context.objects_in_mode if edit else context.selected_objects
    objects = [ob for ob in source if ob.type == 'MESH']
    records = {}
    for ob in objects:
        if not ob.is_editable or not ob.data.is_editable:
            raise ValueError(f"'{ob.name}' is read-only")
        indices = {i for i, slot in enumerate(ob.material_slots) if slot.material == material}
        matches = tuple(i for i, face in enumerate(face_data(ob.data, edit))
                        if face.material_index in indices and not face.hide)
        pointer = ob.data.as_pointer()
        if pointer in records and records[pointer][1] != matches:
            raise ValueError('Shared mesh instances have different material overrides; make them single-user first')
        records[pointer] = (ob.data, matches)
    if not any(matches for mesh, matches in records.values()):
        raise ValueError('No visible polygons use this material on the selected meshes')
    if not edit:
        with context.temp_override(object=objects[0], active_object=objects[0]):
            bpy.ops.object.mode_set(mode='EDIT')
    context.tool_settings.mesh_select_mode = (False, False, True)
    for mesh, matches in records.values():
        bm = bmesh.from_edit_mesh(mesh)
        bm.select_mode = {'FACE'}
        bm.select_history.clear()
        for face in bm.faces:
            face.select_set(False)
        for edge in bm.edges:
            edge.select_set(False)
        for vert in bm.verts:
            vert.select_set(False)
        bm.faces.ensure_lookup_table()
        for index in matches:
            bm.faces[index].select_set(True)
        bm.select_flush_mode()
        update_mesh(mesh, True)
    return sum(len(matches) for mesh, matches in records.values())


class MODEST_OT_select_material_polygons(bpy.types.Operator):
    bl_idname = 'modest.select_material_polygons'
    bl_label = 'Select Polygons'
    bl_description = 'Replace face selection with visible faces using this material on selected meshes'
    bl_options = {'UNDO'}
    token: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        owner = _dialogs.get(self.token)
        if not _enabled or owner is None:
            return {'CANCELLED'}
        try:
            validate_scope(context, owner._scope)
            select_polygons(context, find_material(owner.material_name.strip()))
        except (ValueError, ReferenceError, RuntimeError) as exc:
            self.report({'INFO'}, str(exc))
            return {'CANCELLED'}
        _dialogs.pop(self.token, None)
        owner._selection_done = True
        return {'FINISHED'}


def is_neutral_fallback(mat):
    return (mat.library is None and mat.get('modest_neutral_fallback',False)
            and mat.get('modest_neutral_signature')==neutral_signature(mat))


def neutral_signature(mat):
    def value(socket):
        v=getattr(socket,'default_value',None)
        if hasattr(v,'__iter__') and not isinstance(v,str):return tuple(v)
        return v
    tree=mat.node_tree
    return repr((bool(mat.use_nodes),tuple(mat.diffuse_color),mat.metallic,mat.roughness,
        [(n.name,n.bl_idname,n.mute,[(s.identifier,value(s)) for s in n.inputs]) for n in tree.nodes] if tree else [],
        [(l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier) for l in tree.links] if tree else []))


class MODEST_PG_material_choice(bpy.types.PropertyGroup):
    """Name stores the library-qualified label used by the native search widget."""


def material_names():
    return sorted((m.name_full for m in bpy.data.materials), key=str.casefold)


def choose_material(self,context):
    # A real material may itself be named __NONE__.
    if find_material(self.material_list) is not None:
        self.material_name=self.material_list


def name_get(self):return self.material_name


def name_set(self,value):self.material_name=value


class MODEST_OT_material_tag(bpy.types.Operator):
    bl_idname='modest.material_tag'
    bl_label='Modo Material Tag'
    bl_description='Assign any file material, or create one. No selected faces means all faces'
    bl_options={'UNDO'}
    binding_owner: StringProperty(default='modest.material.v1',options={'HIDDEN'})
    material_name: StringProperty(name='Name',default='Material')
    name_a: StringProperty(name='Name',get=name_get,set=name_set,options={'SKIP_SAVE'})
    name_b: StringProperty(name='Name',get=name_get,set=name_set,options={'SKIP_SAVE'})
    material_choices: CollectionProperty(type=MODEST_PG_material_choice,options={'SKIP_SAVE'})
    material_list: StringProperty(name='Select Material',update=choose_material,options={'SKIP_SAVE'})
    color: FloatVectorProperty(name='Color',subtype='COLOR',size=3,
                              min=0,max=1,default=(.8,.8,.8))

    @classmethod
    def poll(cls,context):
        return (_enabled and context.area and context.area.type=='VIEW_3D'
                and context.region and context.region.type=='WINDOW' and eligible(context))

    def invoke(self,context,event):
        try:
            self._scope=collect_scope(context)
        except (ValueError,ReferenceError,RuntimeError) as exc:
            self.report({'INFO'},str(exc));return {'CANCELLED'}
        self.material_name=_last_material or 'Material'
        self.material_choices.clear()
        for name in material_names():
            self.material_choices.add().name = name
        self.color=(.8,.8,.8)
        self._token=str(self.as_pointer())
        _dialogs[self._token]=self
        status=context.window_manager.invoke_props_dialog(self,width=420,confirm_text='Assign')
        bpy.ops.modest.material_keys('INVOKE_DEFAULT',token=self._token)
        return status

    def draw(self,context):
        self._popup_region=getattr(context,'region_popup',None) or context.region
        scope=self._scope
        col=self.layout.column()
        row=col.row(align=True)
        field=row.row();field.activate_init=True
        field.prop(self,'name_b' if getattr(self,'_field_flip',False) else 'name_a')
        picker = row.row(align=True)
        picker.ui_units_x = 1.6
        picker.prop_search(self, 'material_list', self, 'material_choices', text='', icon='DOWNARROW_HLT')
        mat=find_material(self.material_name.strip())
        color_row=col.row()
        if mat:
            color_row.enabled=False
            color_row.prop(mat,'diffuse_color',text='Color')
        else:color_row.prop(self,'color')
        qualifier='all' if scope['all_faces'] else 'selected'
        col.label(text=f"{scope['faces']} {qualifier} faces on {scope['objects']} mesh objects")
        col.operator('modest.select_material_polygons', text='Select Polygons').token = self._token

    def check(self,context):
        return True

    def execute(self,context):
        global _last_material
        _dialogs.pop(getattr(self,'_token',''),None)
        if getattr(self, '_selection_done', False):
            return {'CANCELLED'}
        if not _enabled:
            return {'CANCELLED'}
        try:
            scope=getattr(self,'_scope',None) or collect_scope(context)
            name=self.material_name.strip()
            mat=find_material(name)
            assigned=apply(context,scope,material=mat,name=None if mat else name,color=self.color)
            _last_material=assigned.name_full
            return {'FINISHED'}
        except (ValueError,ReferenceError,RuntimeError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}

    def cancel(self,context):
        _dialogs.pop(getattr(self,'_token',''),None)


class MODEST_OT_material_keys(bpy.types.Operator):
    bl_idname='modest.material_keys'
    bl_label='Material Name Arrow Keys'
    bl_options={'INTERNAL'}
    token: StringProperty(options={'HIDDEN','SKIP_SAVE'})

    def invoke(self,context,event):
        if self.token not in _dialogs:return {'CANCELLED'}
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,context,event):
        owner=_dialogs.get(self.token)
        if not owner or not _enabled:return {'FINISHED','PASS_THROUGH'}
        # Once the user clicks a field/dropdown/color picker, native widgets own
        # keyboard navigation. Never steal their arrow keys.
        if event.type in {'LEFTMOUSE','RIGHTMOUSE','MIDDLEMOUSE','TAB'} and event.value=='PRESS':
            return {'FINISHED','PASS_THROUGH'}
        if event.type in {'ESC','RET','NUMPAD_ENTER','WINDOW_DEACTIVATE'}:
            return {'FINISHED','PASS_THROUGH'}
        if event.type in {'UP_ARROW','DOWN_ARROW'} and event.value=='PRESS' and not (event.ctrl or event.shift or event.alt or event.oskey):
            names=material_names()
            if names:
                current=owner.material_name.strip()
                index=names.index(current) if current in names else (-1 if event.type=='DOWN_ARROW' else 0)
                owner.material_name=names[(index+(1 if event.type=='DOWN_ARROW' else -1))%len(names)]
                owner._field_flip=not getattr(owner,'_field_flip',False)
                region=getattr(owner,'_popup_region',None)
                if region:region.tag_refresh_ui();region.tag_redraw()
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


class MODEST_OT_material_dispatch(bpy.types.Operator):
    bl_idname='modest.material_dispatch'
    bl_label='Modest Material Tag Dispatcher'
    bl_options={'INTERNAL'}

    def invoke(self,context,event):
        self._key=context.window.as_pointer()
        if not _enabled or self._key in _dispatchers:
            return {'CANCELLED'}
        self._alive=True
        _dispatchers[self._key]=self
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,context,event):
        if not self._alive or not _enabled:
            if _dispatchers.get(self._key)==self:_dispatchers.pop(self._key,None)
            return {'FINISHED','PASS_THROUGH'}
        if event.type!='M' or event.value!='PRESS' or event.shift or event.ctrl or event.alt or event.oskey:
            return {'PASS_THROUGH'}
        if not eligible(context):return {'PASS_THROUGH'}
        for area in context.window.screen.areas:
            if area.type!='VIEW_3D':continue
            if any(r.type!='WINDOW' and r.width>1 and r.height>1 and
                   r.x<=event.mouse_x<r.x+r.width and r.y<=event.mouse_y<r.y+r.height
                   for r in area.regions):continue
            for region in area.regions:
                if (region.type=='WINDOW' and region.x<=event.mouse_x<region.x+region.width
                    and region.y<=event.mouse_y<region.y+region.height):
                    with bpy.context.temp_override(area=area,region=region):
                        bpy.ops.modest.material_tag('INVOKE_DEFAULT',True)
                    return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


_observer_lifetime = WindowObservers(_dispatchers, lambda: _enabled,
    lambda: bpy.ops.modest.material_dispatch('INVOKE_DEFAULT'),
    'MODEST_OT_material_dispatch', area_type=None)


def stop_dispatchers():
    _observer_lifetime.stop(ensure_dispatchers)


def ensure_dispatchers():
    return _observer_lifetime.ensure()


@persistent
def before_load(_):
    _dialogs.clear()
    stop_dispatchers()


@persistent
def after_load(_):
    _observer_lifetime.start(ensure_dispatchers)


def configure(enabled=False):
    global _enabled
    _enabled=bool(enabled)
    if not enabled:
        _dialogs.clear()
        stop_dispatchers()
        for km,kmi in reversed(_items):
            try:km.keymap_items.remove(kmi)
            except (ReferenceError,RuntimeError):pass
        _items.clear()
        bpy.context.window_manager.keyconfigs.update()
        return
    kc=bpy.context.window_manager.keyconfigs.addon
    if kc and not _items:
        km=kc.keymaps.new(name='3D View',space_type='VIEW_3D',region_type='WINDOW')
        item=km.keymap_items.new('modest.material_tag','M','PRESS',head=True)
        item.properties.binding_owner='modest.material.v1'
        _items.append((km,item))
        bpy.context.window_manager.keyconfigs.update()
    _observer_lifetime.start(ensure_dispatchers)


def register():
    try:
        for cls in (MODEST_PG_material_choice,MODEST_OT_material_tag,MODEST_OT_material_keys,MODEST_OT_material_dispatch,
                    MODEST_OT_select_material_polygons):
            if cls not in _registered:
                bpy.utils.register_class(cls);_registered.append(cls)
        _observer_lifetime.load_handlers(before_load, after_load, True)
    except Exception:
        unregister();raise


def unregister():
    _observer_lifetime.load_handlers(before_load, after_load, False)
    _dialogs.clear()
    configure(False)
    for cls in reversed(_registered):bpy.utils.unregister_class(cls)
    _registered.clear()
