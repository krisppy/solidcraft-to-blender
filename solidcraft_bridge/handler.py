import math
import os
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict

import bmesh
import bpy
import mathutils
import numpy as np


class SceneHandler:
    """Manages syncing SolidCraft geometry into Blender collections with undo-safe in-place mesh updates."""

    def __init__(self):
        self.client = None
        self.designs = {}

    def on_connect(self):
        self.designs = {}
        self.report({'INFO'}, "Connected to SolidCraft")

    def on_disconnect(self):
        self.designs = {}
        self.report({'INFO'}, "Disconnected from SolidCraft")

    def report(self, level, message):
        lvl = next(iter(level)) if isinstance(level, set) and level else "INFO"
        print(f"[SolidCraft Bridge][{lvl}] {message}")

    def _inbox_for_design(self, design_name):
        root_col = bpy.data.collections.get("SolidCraft")
        if not root_col:
            root_col = bpy.data.collections.new("SolidCraft")
            bpy.context.scene.collection.children.link(root_col)

        design_col = root_col.children.get(design_name)
        if not design_col:
            design_col = bpy.data.collections.new(design_name)
            root_col.children.link(design_col)

        inbox_col = next((c for c in design_col.children if c.get("solidcraft_inbox")), None)
        if not inbox_col:
            inbox_col = bpy.data.collections.new("Inbox")
            design_col.children.link(inbox_col)
            inbox_col["solidcraft_inbox"] = True

        return inbox_col

    def _prepare(self, design_name):
        """Rescan Inbox before every sync so Undo/Redo never leaves stale Python references."""
        inbox_col = self._inbox_for_design(design_name)

        def gather_objects(col):
            objs = list(col.objects)
            for child in col.children:
                objs.extend(gather_objects(child))
            return objs

        existing = {}
        for obj in gather_objects(inbox_col):
            sc_id = obj.get("solidcraft_id")
            if sc_id is not None:
                existing[str(sc_id)] = obj

        self.designs[design_name] = existing
        return inbox_col

    def on_sync(self, design_name, design_info, file_path, file_format, unit_scale=0.001, weld_vertices=True, quad_mode="ALL_QUADS"):
        if not file_path or not os.path.isfile(file_path):
            raise FileNotFoundError(f"Exported file not found: {file_path}")

        bpy.ops.ed.undo_push(message="SolidCraft Sync")
        inbox_col = self._prepare(design_name)

        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".3mf" or file_format in ("3mf", "3mf-tagged"):
            bodies = parse_3mf_file(file_path, unit_scale=unit_scale)
            synced_ids = self._sync_parsed_bodies(
                design_name, inbox_col, bodies, weld_vertices=weld_vertices, quad_mode=quad_mode
            )
        else:
            synced_ids = self._sync_via_blender_importer(
                design_name, inbox_col, file_path, unit_scale=unit_scale, quad_mode=quad_mode
            )

        # Remove objects from Inbox that no longer exist in SolidCraft
        existing = self.designs.get(design_name, {})
        for sc_id in list(existing.keys()):
            if sc_id not in synced_ids:
                obj = existing.pop(sc_id, None)
                if obj is not None:
                    bpy.data.objects.remove(obj, do_unlink=True)

        bpy.ops.ed.undo_push(message="/SolidCraft Sync")
        return len(synced_ids)

    def _sync_parsed_bodies(self, design_name, inbox_col, bodies, weld_vertices=True, quad_mode="ALL_QUADS"):
        existing = self.designs[design_name]
        synced_ids = set()

        for body in bodies:
            sc_id = str(body["id"])
            name = body["name"]
            verts = body["vertices"]
            tris = body["triangles"]
            tri_face_ids = body["face_ids"]

            if len(verts) == 0 or len(tris) == 0:
                continue

            synced_ids.add(sc_id)

            # Reorder triangles so triangles sharing the same CAD face_id are contiguous
            # (required by the Plasticity-style [group_start, group_count] loop indexing).
            verts_arr, indices, groups, face_ids = build_grouped_mesh_arrays(
                verts, tris, tri_face_ids, weld_vertices=weld_vertices
            )

            obj = existing.get(sc_id)
            if obj is None:
                mesh = bpy.data.meshes.new(name)
                populate_mesh_geometry(mesh, verts_arr, indices, groups, face_ids, quad_mode=quad_mode)
                obj = bpy.data.objects.new(name, mesh)
                obj["solidcraft_id"] = sc_id
                obj["solidcraft_design"] = design_name
                inbox_col.objects.link(obj)
                existing[sc_id] = obj
            else:
                if obj.mode == 'EDIT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                obj.name = name
                populate_mesh_geometry(obj.data, verts_arr, indices, groups, face_ids, quad_mode=quad_mode)
                if obj.name not in inbox_col.objects:
                    inbox_col.objects.link(obj)

        return synced_ids

    def _sync_via_blender_importer(self, design_name, inbox_col, file_path, unit_scale=0.001, quad_mode="ALL_QUADS"):
        """Fallback importer for GLB / OBJ / STL that swaps mesh datablocks in-place to preserve materials & modifiers."""
        ext = os.path.splitext(file_path)[1].lower()
        existing = self.designs[design_name]
        synced_ids = set()

        prev_objects = set(bpy.data.objects)
        prev_active = bpy.context.view_layer.objects.active
        prev_selected = list(bpy.context.selected_objects)

        try:
            if ext in (".glb", ".gltf"):
                bpy.ops.import_scene.gltf(filepath=file_path)
            elif ext in (".usd", ".usda", ".usdc", ".usdz"):
                try:
                    bpy.ops.wm.usd_import(
                        filepath=file_path,
                        import_materials=True,
                        import_usd_preview=True,
                        set_material_blend=True,
                    )
                except TypeError:
                    bpy.ops.wm.usd_import(filepath=file_path)
            elif ext == ".obj":
                bpy.ops.wm.obj_import(filepath=file_path, global_scale=unit_scale)
            elif ext == ".stl":
                bpy.ops.wm.stl_import(filepath=file_path, global_scale=unit_scale)
            else:
                raise RuntimeError(f"Unsupported bridge format: {ext}")

            imported = [o for o in bpy.data.objects if o not in prev_objects]
            mesh_objs = [o for o in imported if o.type == 'MESH']

            for idx, imp_obj in enumerate(mesh_objs):
                base_name = imp_obj.name.split(".")[0] if "." in imp_obj.name else imp_obj.name
                sc_id = f"{base_name}_{idx}" if base_name in synced_ids else base_name
                synced_ids.add(sc_id)

                # Extract world-transformed vertices (GLB and USD are already in meters; OBJ/STL scaled by importer)
                scale_factor = 1.0 if ext in (".glb", ".gltf", ".usd", ".usda", ".usdc", ".usdz", ".obj", ".stl") else unit_scale
                mesh_copy = imp_obj.data.copy()
                if not imp_obj.matrix_world.is_identity:
                    mesh_copy.transform(imp_obj.matrix_world)
                if abs(scale_factor - 1.0) > 1e-6:
                    mesh_copy.transform(mathutils.Matrix.Scale(scale_factor, 4))

                if quad_mode != "NONE":
                    _convert_mesh_to_quads(mesh_copy, quad_mode=quad_mode)

                # Build fallback angle-based face groups so CAD utilities still work
                assign_angle_based_face_groups(mesh_copy, angle_deg=25.0)

                target = existing.get(sc_id)
                if target is None:
                    new_obj = bpy.data.objects.new(base_name, mesh_copy)
                    new_obj["solidcraft_id"] = sc_id
                    new_obj["solidcraft_design"] = design_name
                    inbox_col.objects.link(new_obj)
                    existing[sc_id] = new_obj
                else:
                    if target.mode == 'EDIT':
                        bpy.ops.object.mode_set(mode='OBJECT')
                    old_mesh = target.data
                    # Preserve user's existing Blender material slots on the target object
                    old_mats = list(old_mesh.materials)
                    target.data = mesh_copy
                    if old_mats:
                        target.data.materials.clear()
                        for mat in old_mats:
                            target.data.materials.append(mat)
                    if old_mesh.users == 0:
                        bpy.data.meshes.remove(old_mesh)

            # Remove temporary imported objects
            for imp_obj in imported:
                data = imp_obj.data
                bpy.data.objects.remove(imp_obj, do_unlink=True)
                if data and getattr(data, "users", 1) == 0 and isinstance(data, bpy.types.Mesh):
                    bpy.data.meshes.remove(data)

        finally:
            for obj in bpy.context.selected_objects:
                obj.select_set(False)
            for obj in prev_selected:
                if obj and obj.name in bpy.data.objects:
                    obj.select_set(True)
            if prev_active and prev_active.name in bpy.data.objects:
                bpy.context.view_layer.objects.active = prev_active

        return synced_ids


# =============================================================================
# 3MF / 3mf-tagged Parser (Zero external dependencies)
# =============================================================================

def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _parse_3mf_transform(transform_str: str) -> np.ndarray:
    """Parse a 3MF 12-float affine matrix string into a 4x4 numpy matrix."""
    vals = [float(x) for x in transform_str.split()]
    if len(vals) != 12:
        return np.eye(4, dtype=np.float64)
    # 3MF stores row-vector transform: [m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32]
    mat = np.eye(4, dtype=np.float64)
    mat[0, :3] = vals[0:3]
    mat[1, :3] = vals[3:6]
    mat[2, :3] = vals[6:9]
    mat[3, :3] = vals[9:12]
    return mat


def _extract_triangle_face_tag(elem):
    """Extract B-Rep face tag from a 3MF <triangle> element (supports SolidCraft 3mf-tagged conventions)."""
    for attr_name, attr_val in elem.attrib.items():
        local = _strip_ns(attr_name).lower()
        if local in ("face", "face_id", "faceid", "brep_face", "tag", "group", "p1"):
            try:
                return int(attr_val)
            except ValueError:
                return abs(hash(attr_val)) & 0x7FFFFFFF
    return None


def parse_3mf_file(filepath: str, unit_scale: float = 0.001):
    """Parse a .3mf (or SolidCraft 3mf-tagged) archive into a list of body dicts."""
    with zipfile.ZipFile(filepath, "r") as zf:
        names = zf.namelist()
        model_path = next(
            (n for n in names if n.lower() == "3d/3dmodel.model"),
            next((n for n in names if n.lower().endswith(".model")), None),
        )
        if not model_path:
            raise ValueError("No .model file found inside 3MF archive")

        # Parse all .model XML files in the archive (handles Production Extension sub-models)
        models_by_path = {}
        for name in names:
            if name.lower().endswith(".model"):
                raw = zf.read(name)
                norm_path = "/" + name.lstrip("/")
                models_by_path[norm_path.lower()] = ET.fromstring(raw)

        root_key = ("/" + model_path.lstrip("/")).lower()
        root_xml = models_by_path[root_key]

        # Detect 3MF unit attribute (SolidCraft typically exports in millimeter)
        unit_attr = root_xml.attrib.get("unit", "millimeter").lower()
        # User's unit_scale defaults to 0.001 (mm -> m). Respect it directly for mm; adjust if 3MF is in m/cm/in.
        unit_factor = unit_scale
        if unit_attr == "meter":
            unit_factor = unit_scale * 1000.0
        elif unit_attr == "centimeter":
            unit_factor = unit_scale * 10.0
        elif unit_attr == "inch":
            unit_factor = unit_scale * 25.4

        # Index all <object> definitions by (model_path, object_id)
        objects_map = {}
        for m_path, m_root in models_by_path.items():
            for elem in m_root.iter():
                if _strip_ns(elem.tag) == "object":
                    obj_id = elem.attrib.get("id")
                    if obj_id is not None:
                        objects_map[(m_path, obj_id)] = elem

        results = []

        def collect_object(m_path, obj_id, parent_mat, path_prefix=""):
            obj_elem = objects_map.get((m_path, obj_id))
            if obj_elem is None:
                return

            obj_name = obj_elem.attrib.get("name") or f"Body_{obj_id}"
            full_id = f"{path_prefix}/{obj_id}" if path_prefix else str(obj_id)

            mesh_elem = None
            components_elem = None
            for child in obj_elem:
                tag = _strip_ns(child.tag)
                if tag == "mesh":
                    mesh_elem = child
                elif tag == "components":
                    components_elem = child

            if mesh_elem is not None:
                verts = []
                tris = []
                face_ids = []
                for sub in mesh_elem:
                    stag = _strip_ns(sub.tag)
                    if stag == "vertices":
                        for v in sub:
                            if _strip_ns(v.tag) == "vertex":
                                verts.append((
                                    float(v.attrib["x"]),
                                    float(v.attrib["y"]),
                                    float(v.attrib["z"]),
                                ))
                    elif stag == "triangles":
                        for t in sub:
                            if _strip_ns(t.tag) == "triangle":
                                tris.append((
                                    int(t.attrib["v1"]),
                                    int(t.attrib["v2"]),
                                    int(t.attrib["v3"]),
                                ))
                                face_ids.append(_extract_triangle_face_tag(t))

                if verts and tris:
                    v_arr = np.asarray(verts, dtype=np.float64)
                    # Apply 3MF row-vector affine transform: [x, y, z, 1] @ parent_mat
                    ones = np.ones((len(v_arr), 1), dtype=np.float64)
                    v_hom = np.hstack((v_arr, ones))
                    v_transformed = (v_hom @ parent_mat)[:, :3] * unit_factor

                    results.append({
                        "id": full_id,
                        "name": obj_name,
                        "vertices": v_transformed.astype(np.float32),
                        "triangles": np.asarray(tris, dtype=np.int32),
                        "face_ids": face_ids,
                    })

            if components_elem is not None:
                for comp_idx, comp in enumerate(components_elem):
                    if _strip_ns(comp.tag) != "component":
                        continue
                    c_obj_id = comp.attrib.get("objectid")
                    if c_obj_id is None:
                        continue
                    # Support Production Extension p:path
                    c_path = m_path
                    for k, v in comp.attrib.items():
                        if _strip_ns(k) == "path":
                            c_path = ("/" + v.lstrip("/")).lower()
                            break
                    c_mat = np.eye(4, dtype=np.float64)
                    if "transform" in comp.attrib:
                        c_mat = _parse_3mf_transform(comp.attrib["transform"])
                    combined = c_mat @ parent_mat
                    collect_object(c_path, c_obj_id, combined, path_prefix=f"{full_id}_c{comp_idx}")

        # Walk <build><item> entries
        build_items = []
        for elem in root_xml:
            if _strip_ns(elem.tag) == "build":
                for item in elem:
                    if _strip_ns(item.tag) == "item":
                        build_items.append(item)

        if build_items:
            for item_idx, item in enumerate(build_items):
                obj_id = item.attrib.get("objectid")
                if obj_id is None:
                    continue
                item_mat = np.eye(4, dtype=np.float64)
                if "transform" in item.attrib:
                    item_mat = _parse_3mf_transform(item.attrib["transform"])
                collect_object(root_key, obj_id, item_mat, path_prefix=f"item{item_idx}")
        else:
            # Fallback: iterate all objects in root model
            for (m_path, obj_id) in objects_map:
                if m_path == root_key:
                    collect_object(m_path, obj_id, np.eye(4, dtype=np.float64))

        return results


def build_grouped_mesh_arrays(verts, tris, tri_face_ids, weld_vertices=True):
    """Weld optional duplicate vertices and sort triangles by face_id into contiguous loop groups."""
    verts_arr = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
    tris_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3)

    if weld_vertices and len(verts_arr) > 0:
        # Quantize slightly to weld identical vertices from triangle soups
        quantized = np.round(verts_arr.astype(np.float64), decimals=6)
        _, unique_idx, inverse = np.unique(
            quantized, axis=0, return_index=True, return_inverse=True
        )
        verts_arr = verts_arr[unique_idx]
        tris_arr = inverse[tris_arr].astype(np.int32)

    # Filter degenerate triangles (where two vertex indices match)
    valid_mask = (
        (tris_arr[:, 0] != tris_arr[:, 1])
        & (tris_arr[:, 1] != tris_arr[:, 2])
        & (tris_arr[:, 2] != tris_arr[:, 0])
    )
    tris_arr = tris_arr[valid_mask]
    if tri_face_ids:
        filtered_tags = [t for t, keep in zip(tri_face_ids, valid_mask) if keep]
    else:
        filtered_tags = []

    has_tags = bool(filtered_tags) and any(t is not None for t in filtered_tags)
    if not has_tags:
        # Compute fallback face groups from triangle dihedral angle connectivity
        filtered_tags = _compute_angle_face_groups(verts_arr, tris_arr, angle_deg=25.0)

    # Replace any remaining None with 0
    clean_tags = [0 if t is None else int(t) for t in filtered_tags]

    # Sort triangles by face tag so each CAD face forms a single contiguous loop slice
    order = np.argsort(np.asarray(clean_tags, dtype=np.int64), kind="stable")
    tris_sorted = tris_arr[order]
    tags_sorted = [clean_tags[i] for i in order]

    indices = tris_sorted.ravel().astype(np.int32)
    groups = []
    face_ids = []

    if tags_sorted:
        cur_tag = tags_sorted[0]
        cur_start = 0
        cur_count = 0
        for tag in tags_sorted:
            if tag != cur_tag:
                groups.extend([cur_start, cur_count])
                face_ids.append(cur_tag)
                cur_start += cur_count
                cur_count = 0
                cur_tag = tag
            cur_count += 3
        groups.extend([cur_start, cur_count])
        face_ids.append(cur_tag)

    return verts_arr, indices, groups, face_ids


def _compute_angle_face_groups(verts_arr, tris_arr, angle_deg=25.0):
    """Group connected triangles whose normals differ by less than angle_deg."""
    n_tris = len(tris_arr)
    if n_tris == 0:
        return []

    v0 = verts_arr[tris_arr[:, 0]]
    v1 = verts_arr[tris_arr[:, 1]]
    v2 = verts_arr[tris_arr[:, 2]]
    normals = np.cross(v1 - v0, v2 - v0)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    lengths[lengths == 0] = 1.0
    normals = normals / lengths

    edge_to_tris = defaultdict(list)
    for ti, (a, b, c) in enumerate(tris_arr):
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            edge_to_tris[key].append(ti)

    cos_thresh = math.cos(math.radians(angle_deg))
    adj = defaultdict(list)
    for tri_list in edge_to_tris.values():
        if len(tri_list) == 2:
            t1, t2 = tri_list
            if float(np.dot(normals[t1], normals[t2])) >= cos_thresh:
                adj[t1].append(t2)
                adj[t2].append(t1)

    group_ids = [-1] * n_tris
    gid = 1
    for start in range(n_tris):
        if group_ids[start] != -1:
            continue
        stack = [start]
        group_ids[start] = gid
        while stack:
            cur = stack.pop()
            for nxt in adj[cur]:
                if group_ids[nxt] == -1:
                    group_ids[nxt] = gid
                    stack.append(nxt)
        gid += 1

    return group_ids


def populate_mesh_geometry(mesh, verts_arr, indices, groups, face_ids, quad_mode="ALL_QUADS"):
    """Populate a Blender Mesh datablock in-place with CAD face group metadata."""
    mesh.clear_geometry()

    n_verts = len(verts_arr)
    n_loops = len(indices)
    n_polys = n_loops // 3

    if n_verts == 0 or n_polys == 0:
        mesh["groups"] = []
        mesh["face_ids"] = []
        mesh.update()
        return

    mesh.vertices.add(n_verts)
    mesh.vertices.foreach_set("co", verts_arr.ravel())

    mesh.loops.add(n_loops)
    mesh.loops.foreach_set("vertex_index", indices)

    mesh.polygons.add(n_polys)
    mesh.polygons.foreach_set("loop_start", np.arange(0, n_loops, 3, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(n_polys, 3, dtype=np.int32))
    mesh.polygons.foreach_set("use_smooth", [True] * n_polys)

    mesh.update()

    if quad_mode != "NONE":
        groups, face_ids = _convert_grouped_tris_to_quads(mesh, groups, face_ids, quad_mode=quad_mode)
    else:
        # Mark boundary edges between CAD face groups as sharp so smooth shading looks crisp
        _mark_group_boundary_edges_sharp(mesh, groups)

    # Store as concrete Python lists (required in Blender 4.2+)
    mesh["groups"] = list(groups)
    mesh["face_ids"] = list(face_ids)


def _quadrangulate_bmesh(bm, group_layer=None):
    """Split every face into 4-sided quads (triangles -> 3 quads, quads -> 4 quads) with zero T-junctions."""
    orig_faces = list(bm.faces)
    orig_edges = list(bm.edges)
    if not orig_faces:
        return

    mid_verts = {}
    for e in orig_edges:
        co = (e.verts[0].co + e.verts[1].co) * 0.5
        mid_verts[e] = bm.verts.new(co)

    face_records = []
    for f in orig_faces:
        g_idx = f[group_layer] if group_layer is not None else 0
        verts = [l.vert for l in f.loops]
        edges = [l.edge for l in f.loops]
        c_vert = bm.verts.new(f.calc_center_median())
        face_records.append((g_idx, f.smooth, c_vert, verts, edges))

    for f in orig_faces:
        bm.faces.remove(f)
    for e in orig_edges:
        bm.edges.remove(e)

    for g_idx, smooth, c_vert, verts, edges in face_records:
        n = len(verts)
        for i in range(n):
            v_i = verts[i]
            m_next = mid_verts[edges[i]]
            m_prev = mid_verts[edges[(i - 1) % n]]
            new_f = bm.faces.new((v_i, m_next, c_vert, m_prev))
            new_f.smooth = smooth
            if group_layer is not None:
                new_f[group_layer] = g_idx

    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()


def _convert_mesh_to_quads(mesh, quad_mode="ALL_QUADS", face_angle_deg=60.0, shape_angle_deg=175.0):
    """Convert triangles to quads on a generic Blender Mesh (e.g. GLB/OBJ/STL fallback)."""
    if len(mesh.polygons) == 0:
        return
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    if len(bm.faces) >= 2:
        bmesh.ops.join_triangles(
            bm,
            faces=list(bm.faces),
            cmp_seam=True,
            cmp_sharp=True,
            cmp_uvs=True,
            cmp_vcols=False,
            cmp_materials=True,
            angle_face_threshold=math.radians(face_angle_deg),
            angle_shape_threshold=math.radians(shape_angle_deg),
        )
    if quad_mode == "ALL_QUADS":
        _quadrangulate_bmesh(bm)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def _convert_grouped_tris_to_quads(mesh, groups, face_ids, quad_mode="ALL_QUADS", face_angle_deg=60.0, shape_angle_deg=175.0):
    """Convert triangles to quads within each CAD face group, preserving group boundaries & contiguous loop ranges."""
    if not groups or len(mesh.polygons) == 0:
        return groups, face_ids

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    group_layer = bm.faces.layers.int.new("_sc_group_idx")

    group_idx = 0
    group_start = groups[0]
    group_count = groups[1]
    num_groups = len(groups) // 2

    faces_by_group = defaultdict(list)
    for poly in mesh.polygons:
        while group_idx + 1 < num_groups and poly.loop_start >= group_start + group_count:
            group_idx += 1
            group_start = groups[group_idx * 2]
            group_count = groups[group_idx * 2 + 1]
        bm_face = bm.faces[poly.index]
        bm_face[group_layer] = group_idx
        faces_by_group[group_idx].append(bm_face)

    face_rad = math.radians(face_angle_deg)
    shape_rad = math.radians(shape_angle_deg)
    for g_idx, g_faces in faces_by_group.items():
        if len(g_faces) < 2:
            continue
        res = bmesh.ops.join_triangles(
            bm,
            faces=g_faces,
            cmp_seam=False,
            cmp_sharp=False,
            cmp_uvs=False,
            cmp_vcols=False,
            cmp_materials=False,
            angle_face_threshold=face_rad,
            angle_shape_threshold=shape_rad,
        )
        for new_face in res.get("faces", ()):
            if new_face.is_valid:
                new_face[group_layer] = g_idx

    if quad_mode == "ALL_QUADS":
        # Split every face via face-center-to-edge-midpoint quadrangulation
        # (triangles -> 3 quads, quads -> 4 quads), guaranteeing 100% quad faces.
        _quadrangulate_bmesh(bm, group_layer=group_layer)

    # Mark boundary edges between CAD face groups as sharp
    for edge in bm.edges:
        if len(edge.link_faces) == 2:
            g0 = edge.link_faces[0][group_layer]
            g1 = edge.link_faces[1][group_layer]
            edge.smooth = (g0 == g1)

    # Sort faces by group_idx so each CAD face remains a contiguous loop slice
    bm.faces.sort(key=lambda f: f[group_layer])

    new_groups = []
    new_face_ids = []
    cur_g = None
    cur_start = 0
    cur_count = 0

    for bm_face in bm.faces:
        g_idx = bm_face[group_layer]
        n_loops = len(bm_face.loops)
        if cur_g is None:
            cur_g = g_idx
            cur_start = 0
            cur_count = n_loops
        elif g_idx != cur_g:
            new_groups.extend([cur_start, cur_count])
            new_face_ids.append(face_ids[cur_g])
            cur_start += cur_count
            cur_count = n_loops
            cur_g = g_idx
        else:
            cur_count += n_loops

    if cur_g is not None:
        new_groups.extend([cur_start, cur_count])
        new_face_ids.append(face_ids[cur_g])

    bm.faces.layers.int.remove(group_layer)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    return new_groups, new_face_ids


def _mark_group_boundary_edges_sharp(mesh, groups):
    if not groups or len(mesh.polygons) == 0:
        return

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    group_idx = 0
    group_start = groups[0]
    group_count = groups[1]
    num_groups = len(groups) // 2

    face_group = {}
    for poly in mesh.polygons:
        while group_idx + 1 < num_groups and poly.loop_start >= group_start + group_count:
            group_idx += 1
            group_start = groups[group_idx * 2]
            group_count = groups[group_idx * 2 + 1]
        face_group[poly.index] = group_idx

    for edge in bm.edges:
        if len(edge.link_faces) == 2:
            g0 = face_group.get(edge.link_faces[0].index)
            g1 = face_group.get(edge.link_faces[1].index)
            edge.smooth = (g0 == g1)

    bm.to_mesh(mesh)
    bm.free()


def assign_angle_based_face_groups(mesh, angle_deg=25.0):
    """Populate mesh['groups'] and mesh['face_ids'] on an already-imported Blender mesh."""
    if len(mesh.polygons) == 0:
        mesh["groups"] = []
        mesh["face_ids"] = []
        return

    mesh["groups"] = [0, len(mesh.loops)]
    mesh["face_ids"] = [1]
