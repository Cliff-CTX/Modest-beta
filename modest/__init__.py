"""Modest: small, independently switchable workflow features."""
from pathlib import Path
import tomllib

# The extension manifest also supplies legacy-loader metadata. Both loaders
# execute the same source; the build never edits Python or namespace lookups.
_manifest = tomllib.loads(Path(__file__).with_name('blender_manifest.toml').read_text(encoding='utf-8'))
bl_info = {
    'name': _manifest['name'], 'author': _manifest['maintainer'],
    'version': tuple(map(int, _manifest['version'].split('.'))),
    'blender': tuple(map(int, _manifest['blender_version_min'].split('.'))),
    'category': 'Interface', 'description': _manifest['tagline'],
}

import bpy
import traceback
from bpy.props import BoolProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty
from . import graph, image_texture_batch, material_tag, occluded_selection, selection_flow, selection_mouse, update_ui


def refresh(self, context):
    graph.configure(self.graph_mouse, self.key_popup, self.channel_tree)


def refresh_materials(self, context):
    material_tag.configure(self.material_tag)


def refresh_occluded(self, context):
    occluded_selection.configure(self.occluded_selection)


def refresh_selection_flow(self, context):
    selection_flow.configure(self.selection_flow, self.selection_flow_native_q)


def refresh_selection_mouse(self, context):
    selection_mouse.configure(self.selection_mouse)


class MODEST_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    automatic_update_checks: BoolProperty(name='Check for Updates on Startup', default=True)
    automatic_install_updates: BoolProperty(name='Automatically Install Updates', default=True,
        description='Install verified newer releases when active tools, renders and Modest dialogs are finished')

    selection_flow_owned: StringProperty(default='', options={'HIDDEN'})

    selection_mouse: BoolProperty(name='Selection Mouse Controls (Modo Style)', default=True,
        update=refresh_selection_mouse,
        description='3D View Tweak tool: radius-3 circle selection; LMB drag selects, Shift adds, Ctrl subtracts. Double-click bindings are unchanged')

    selection_flow: BoolProperty(name='Q Returns to Selection', default=False,
        update=refresh_selection_flow,
        description='On Q release, return Mesh Edit Mode to Tweak; Blender 5.2.3+')
    selection_flow_native_q: BoolProperty(name='Q Confirms Native Tools (Shared Maps)', default=False,
        update=refresh_selection_flow,
        description='Add Q confirmation for Transform, Bevel, Knife and Standard modal maps across all their modes and editors')

    graph_mouse: BoolProperty(name='Keyframe Mouse Controls (Modo Style)', default=False, update=refresh,
        description='Graph area only: MMB values, RMB timing, Shift+MMB pan')
    key_popup: BoolProperty(name='Double-click Keyframe Values (AE Style)', default=False,
        update=refresh, description='Edit the clicked key without moving the playhead')
    channel_tree: BoolProperty(name='Double-click Channel Tree', default=False,
        update=refresh, description='Double-click empty space on an expandable row to open or close its entire subtree')
    material_tag: BoolProperty(name='Modo Material Tag',default=False,update=refresh_materials,
        description='M chooses any file material or creates one. In face mode, nothing selected means all faces')

    occluded_selection: BoolProperty(name='Occluded Selection Overlay (Modo Style)', default=False,
        update=refresh_occluded, description='Show hidden mesh selections and faint hidden wire context in Solid Edit Mode')
    occluded_context_opacity: FloatProperty(name='Hidden Unselected Edges', default=0.035, min=0, max=1,
        subtype='FACTOR', update=refresh_occluded)
    occluded_max_faces: IntProperty(name='Maximum Face Count', default=occluded_selection.DEFAULT_MAX_FACES,
        min=1, update=refresh_occluded,
        description='Pause above this face count or four times this many total vertices, edges and faces; resume below it')
    occluded_component_opacity: FloatProperty(name='Hidden Selected Edges / Vertices', default=0.25, min=0, max=1,
        subtype='FACTOR', update=refresh_occluded)
    occluded_face_opacity: FloatProperty(name='Hidden Selected Faces', default=0.10, min=0, max=1,
        subtype='FACTOR', update=refresh_occluded)
    occluded_selected_color: FloatVectorProperty(name='Hidden Selection Color', size=3, subtype='COLOR',
        default=(1.0, 0.35, 0.03), min=0, max=1, update=refresh_occluded)
    occluded_context_color: FloatVectorProperty(name='Hidden Wire Color', size=3, subtype='COLOR',
        default=(0.55, 0.55, 0.55), min=0, max=1, update=refresh_occluded)

    def draw(self, context):
        layout = self.layout
        update_ui.draw(layout, context)
        header, box = layout.panel('modest_section_0', default_closed=True)
        header.label(text='Graph Editor', icon='GRAPH')
        if box:
            box.prop(self, 'graph_mouse')
            col = box.column(align=True)
            col.label(text='MMB adjusts values; RMB adjusts timing; Shift+MMB pans.')
            col.label(text='Release the drag button to finish; Escape cancels.')
            col.label(text='Double RMB opens the context menu. Graph Editor only.')
        header, box = layout.panel('modest_section_1', default_closed=True)
        header.label(text='Timeline / Dope Sheet / Graph Editor', icon='KEYFRAME')
        if box:
            box.prop(self, 'key_popup')
            col = box.column(align=True)
            col.label(text='Double-click a key to enter values and move it to another frame.')
            col.label(text='Transform keys group X/Y/Z; single-object summaries show Location, Rotation and Scale.')
            col.label(text='Click an empty diamond to add a missing key. Cancel removes preview additions.')
            col.label(text='Drag fields to preview at the playhead; Tab enters values. OK keeps; Cancel restores.')
            col.label(text='Occupied frames are rejected. The playhead stays put.')
            col.label(text='Expand unrelated summary keys first. Normalized, modified and NLA curves are excluded.')
        header, box = layout.panel('modest_section_2', default_closed=True)
        header.label(text='Timeline / Dope Sheet', icon='OUTLINER')
        if box:
            box.prop(self, 'channel_tree')
            box.label(text='Double-click empty space on a parent row to open or close its whole subtree.')
            box.label(text='Partly open branches expand fully. Individual X/Y/Z rows are left alone.')
        header, box = layout.panel('modest_section_3', default_closed=True)
        header.label(text='Materials',icon='MATERIAL')
        if box:
            box.prop(self,'material_tag')
            box.label(text='M in Object Mode or mesh face mode: choose any file material, or create one with a color.')
            box.label(text='No selected faces means all edited faces. Object Mode assigns all faces on selected meshes.')
        header, box = layout.panel('modest_section_5', default_closed=True)
        header.label(text='Mesh Edit Mode', icon='EDITMODE_HLT')
        if box:
            box.prop(self, 'selection_flow')
            row = box.row()
            row.active = self.selection_flow
            row.prop(self, 'selection_flow_native_q')
            box.label(text='Q press confirms supported operations; release returns to Tweak.')
            box.label(text='Native confirmation maps are shared across modes and editors.')
            box.prop(self, 'selection_mouse')
            box.label(text='Tweak: LMB drag selects; Shift+LMB adds; Ctrl+LMB subtracts (radius 3).')
            box.label(text='Applies wherever the 3D View Tweak tool is used. Double-clicks are unchanged.')
            box.prop(self, 'occluded_selection')
            col = box.column()
            col.active = self.occluded_selection
            col.prop(self, 'occluded_max_faces')
            col.prop(self, 'occluded_context_opacity')
            col.prop(self, 'occluded_component_opacity')
            col.prop(self, 'occluded_face_opacity')
            col.prop(self, 'occluded_selected_color')
            col.prop(self, 'occluded_context_color')
            box.label(text='Solid shading only. Zero opacity hides a layer. Visible highlights stay native.')
            box.label(text='Shows the editable cage; modifier deformation is not followed.')
            box.label(text='Hidden by any geometry. Multiple layers can build opacity.')
            box.label(text='Suppressed for X-Ray, Retopology and In Front objects.')


def register():
    bpy.utils.register_class(MODEST_Preferences)
    try:
        graph.register()
        material_tag.register()
        occluded_selection.register()
        selection_flow.register()
        image_texture_batch.register()
        update_ui.register()
        prefs = bpy.context.preferences.addons.get(__package__)
        if prefs:
            refresh(prefs.preferences, bpy.context)
            refresh_materials(prefs.preferences,bpy.context)
            refresh_occluded(prefs.preferences,bpy.context)
            refresh_selection_mouse(prefs.preferences,bpy.context)
            selection_flow.defer_configure()
    except Exception:
        try:
            unregister()
        except Exception:
            traceback.print_exc()
        raise


def unregister():
    errors = []
    for module in (update_ui, selection_mouse, image_texture_batch, selection_flow, occluded_selection, material_tag, graph):
        try:
            module.unregister()
        except Exception:
            errors.append(module.__name__)
            traceback.print_exc()
    try:
        bpy.utils.unregister_class(MODEST_Preferences)
    except Exception:
        errors.append('preferences')
        traceback.print_exc()
    if errors:
        raise RuntimeError('Modest cleanup incomplete: ' + ', '.join(errors))




