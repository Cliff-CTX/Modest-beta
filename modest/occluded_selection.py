"""Display-only hidden Edit Mesh cage overlay. No mesh or selection writes."""
import traceback
from typing import NamedTuple

import bpy
import bmesh
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

POLL_INTERVAL = 0.15
FIRST_POLL_DELAY = 0.05
DEFAULT_MAX_FACES = 100_000


class MeshSnapshot(NamedTuple):
    """Owned Python values only: safe to compare after undo or a mode change."""
    coordinates: tuple
    vertices: tuple
    edges: tuple
    faces: tuple


class CacheEntry(NamedTuple):
    signature: MeshSnapshot
    batches: dict


class DrawLayer(NamedTuple):
    name: str
    primitive: str
    shader: str
    opacity_property: str
    color_property: str


# One definition for batch types, draw order and preference bindings.
DRAW_LAYERS = (
    DrawLayer('faces', 'TRIS', 'plain', 'occluded_face_opacity', 'occluded_selected_color'),
    DrawLayer('edges', 'LINES', 'line', 'occluded_context_opacity', 'occluded_context_color'),
    DrawLayer('selected_edges', 'LINES', 'line', 'occluded_component_opacity', 'occluded_selected_color'),
    DrawLayer('points', 'POINTS', 'plain', 'occluded_component_opacity', 'occluded_selected_color'),
)

_handle = None
_cache = {}
_shaders = {}
_enabled = False
_suspended = False
_over_limit = False
last_error = None
batch_builds = 0
draw_calls = 0


def report_error():
    """Keep drawing errors observable without printing one on every redraw."""
    global last_error
    error = traceback.format_exc()
    if error != last_error:
        print('Modest occluded overlay:', error)
    last_error = error


def preferences():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def eligible(space):
    return (space.type == 'VIEW_3D' and space.overlay.show_overlays
            and space.shading.type == 'SOLID' and not space.shading.show_xray
            and not space.overlay.show_retopology)


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def snapshot(mesh):
    """Exact comparison: selection-only edits do not reliably tag the depsgraph.

    This O(mesh) poll is deliberately outside drawing. Retain no BMesh references
    across polls, undo or mode changes. Only triangulate/rebuild on actual change.
    """
    bm = bmesh.from_edit_mesh(mesh)
    vertices = list(bm.verts)
    indices = {v: i for i, v in enumerate(vertices)}
    coords = tuple(tuple(v.co) for v in vertices)
    verts = tuple((v.select, v.hide) for v in vertices)
    edges = tuple((indices[e.verts[0]], indices[e.verts[1]], e.select, e.hide)
                  for e in bm.edges)
    faces = tuple((tuple(indices[v] for v in f.verts), f.select, f.hide)
                  for f in bm.faces)
    return bm, indices, MeshSnapshot(coords, verts, edges, faces)


def geometry_layers(bm, indices, signature):
    """Collect cage geometry without retaining any editable-mesh references."""
    coords = signature.coordinates
    groups = {layer.name: [] for layer in DRAW_LAYERS}
    for tri in bm.calc_loop_triangles():
        if tri[0].face.select and not tri[0].face.hide:
            groups['faces'].extend(coords[indices[loop.vert]] for loop in tri)
    for a, b, selected, hidden in signature.edges:
        if not hidden:
            groups['selected_edges' if selected else 'edges'].extend((coords[a], coords[b]))
    groups['points'] = [co for co, (selected, hidden) in zip(coords, signature.vertices)
                        if selected and not hidden]
    return groups


def build(bm, indices, signature):
    global batch_builds
    groups = geometry_layers(bm, indices, signature)
    batches = {}
    for layer in DRAW_LAYERS:
        positions = groups[layer.name]
        if positions:
            batches[layer.name] = batch_for_shader(
                _shaders[layer.shader], layer.primitive, {'pos': positions})
    batch_builds += 1
    return batches


def update_cache(objects):
    global _over_limit
    meshes = {ob.data.as_pointer(): ob.data for ob in objects
              if ob.type == 'MESH' and ob.mode == 'EDIT'}
    prefs = preferences()
    limit = prefs.occluded_max_faces if prefs else DEFAULT_MAX_FACES
    # BMesh counts are current in Edit Mode, unlike mesh.polygons. len() reads
    # the stored count: do not enumerate components or construct snapshots here.
    total_faces = 0
    total_components = 0
    for mesh in meshes.values():
        bm = bmesh.from_edit_mesh(mesh)
        total_faces += len(bm.faces)
        total_components += len(bm.verts) + len(bm.edges) + len(bm.faces)
        # A face-only limit misses loose geometry. Four components per face
        # approximates a regular quad mesh while bounding wire-only meshes too.
        if total_faces > limit or total_components > limit * 4:
            changed = not _over_limit or bool(_cache)
            _over_limit = True
            _cache.clear()
            return changed
    was_over_limit = _over_limit
    _over_limit = False
    changed = was_over_limit
    for key in set(_cache) - set(meshes):
        del _cache[key]
        changed = True
    for key, mesh in meshes.items():
        bm, indices, signature = snapshot(mesh)
        cached = _cache.get(key)
        if cached is None or cached.signature != signature:
            _cache[key] = CacheEntry(signature, build(bm, indices, signature))
            changed = True
    return changed


def poll():
    if not _enabled:
        return None
    if _suspended:
        return POLL_INTERVAL
    try:
        # Include edit objects from each window without changing UI context.
        objects = {}
        for window in bpy.context.window_manager.windows:
            if not window.screen or not any(
                    area.type == 'VIEW_3D' and eligible(area.spaces.active)
                    for area in window.screen.areas):
                continue
            active = window.view_layer.objects.active
            if active is None or active.type != 'MESH' or active.mode != 'EDIT':
                continue
            for ob in window.view_layer.objects:
                if ob.type == 'MESH' and ob.mode == 'EDIT':
                    objects[ob.as_pointer()] = ob
        if update_cache(objects.values()):
            redraw()
    except Exception:
        _cache.clear()
        report_error()
    return POLL_INTERVAL


def draw_batches(context, prefs, batches):
    """Draw in the caller's object matrix and depth/blend state."""
    global draw_calls
    for layer in DRAW_LAYERS:
        batch = batches.get(layer.name)
        opacity = getattr(prefs, layer.opacity_property)
        if batch is None or opacity <= 0:
            continue
        shader = _shaders[layer.shader]
        shader.bind()
        shader.uniform_float('color', (*getattr(prefs, layer.color_property), opacity))
        if layer.primitive == 'LINES':
            shader.uniform_float('viewportSize', (context.region.width, context.region.height))
            shader.uniform_float('lineWidth', 1.0)
        batch.draw(shader)
        draw_calls += 1


def draw():
    context = bpy.context
    if (_suspended or _over_limit or not _enabled or context.mode != 'EDIT_MESH'
            or not context.space_data or not eligible(context.space_data)):
        return
    prefs = preferences()
    if prefs is None:
        return
    blend = gpu.state.blend_get()
    depth = gpu.state.depth_test_get()
    mask = gpu.state.depth_mask_get()
    try:
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('GREATER')
        gpu.state.depth_mask_set(False)
        for ob in context.objects_in_mode:
            if ob.type != 'MESH' or ob.show_in_front or not ob.visible_get(viewport=context.space_data):
                continue
            cached = _cache.get(ob.data.as_pointer())
            if cached is None:
                continue
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(ob.matrix_world)
                draw_batches(context, prefs, cached.batches)
    except Exception:
        report_error()
    finally:
        gpu.state.depth_mask_set(mask)
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)


@persistent
def reset_before(*_):
    global _suspended
    _suspended = True
    clear_draw_resources()


@persistent
def reset_after(*_):
    global _suspended
    _suspended = False
    _cache.clear()
    if _enabled:
        add_draw_handler()
        redraw()


def add_draw_handler():
    global _handle
    if _handle is None:
        _shaders['plain'] = gpu.shader.from_builtin('UNIFORM_COLOR')
        _shaders['line'] = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_VIEW')


def remove_draw_handler():
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None


def clear_draw_resources():
    """Release only resources owned by this module; safe to call repeatedly."""
    global _over_limit
    remove_draw_handler()
    _cache.clear()
    _shaders.clear()
    _over_limit = False


_handlers = (
    (bpy.app.handlers.load_pre, reset_before),
    (bpy.app.handlers.load_post, reset_after),
    (bpy.app.handlers.load_post_fail, reset_after),
    (bpy.app.handlers.undo_pre, reset_before),
    (bpy.app.handlers.undo_post, reset_after),
    (bpy.app.handlers.redo_pre, reset_before),
    (bpy.app.handlers.redo_post, reset_after),
)


def configure(enabled):
    global _enabled, _suspended
    _enabled = bool(enabled)
    _suspended = False
    if _enabled:
        add_draw_handler()
        for handlers, callback in _handlers:
            if callback not in handlers:
                handlers.append(callback)
        if not bpy.app.timers.is_registered(poll):
            bpy.app.timers.register(poll, first_interval=FIRST_POLL_DELAY, persistent=True)
    else:
        if bpy.app.timers.is_registered(poll):
            bpy.app.timers.unregister(poll)
        for handlers, callback in _handlers:
            if callback in handlers:
                handlers.remove(callback)
        clear_draw_resources()
    redraw()


def register():
    pass


def unregister():
    configure(False)
