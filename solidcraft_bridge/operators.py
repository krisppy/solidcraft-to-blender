import math
import random

import bmesh
import bpy


class SelectByFaceIDOperator(bpy.types.Operator):
    bl_idname = "mesh.select_by_solidcraft_face_id"
    bl_label = "Select by SolidCraft Face ID"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'EDIT_MESH':
            return False
        obj = context.active_object
        if not obj or not obj.select_get() or obj.type != 'MESH' or "solidcraft_id" not in obj.keys():
            return False
        return True

    def execute(self, context):
        obj = context.object
        bpy.ops.object.mode_set(mode='EDIT')

        mesh = obj.data
        bm = bmesh.from_edit_mesh(mesh)

        groups = mesh.get("groups")
        if not groups:
            self.report({'ERROR'}, "No CAD face groups found on mesh")
            return {'CANCELLED'}

        face_ids = mesh.get("face_ids")
        if not face_ids:
            self.report({'ERROR'}, "No face_ids found on mesh")
            return {'CANCELLED'}

        selected_group_ids = get_selected_group_ids(groups, bm)

        for face in bm.faces:
            loop_start = face.loops[0].index
            for group_id in selected_group_ids:
                group_start = groups[group_id]
                group_count = groups[group_id + 1]
                if group_start <= loop_start < group_start + group_count:
                    face.select = True
                    break

        bmesh.update_edit_mesh(mesh)
        return {'FINISHED'}


class SelectByFaceIDEdgeOperator(bpy.types.Operator):
    bl_idname = "mesh.select_by_solidcraft_face_id_edge"
    bl_label = "Select by SolidCraft Face ID (Edge)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'EDIT_MESH':
            return False
        obj = context.active_object
        if not obj or not obj.select_get() or obj.type != 'MESH' or "solidcraft_id" not in obj.keys():
            return False
        return True

    def execute(self, context):
        obj = context.object
        bpy.ops.object.mode_set(mode='EDIT')
        mesh = obj.data
        bm = bmesh.from_edit_mesh(mesh)
        groups = mesh.get("groups")

        if not groups:
            self.report({'ERROR'}, "No CAD face groups found on mesh")
            return {'CANCELLED'}

        selected_group_ids = get_selected_group_ids(groups, bm)
        boundary_edges = get_boundary_edges_for_group_ids(groups, bm, selected_group_ids)

        for face in bm.faces:
            loop_start = face.loops[0].index
            for group_id in selected_group_ids:
                group_start = groups[group_id]
                group_count = groups[group_id + 1]
                if group_start <= loop_start < group_start + group_count:
                    face.select = False
                    break

        for edge in boundary_edges:
            edge.select = True

        bmesh.update_edit_mesh(mesh)
        return {'FINISHED'}


class MergeUVSeams(bpy.types.Operator):
    bl_idname = "mesh.solidcraft_merge_uv_seams"
    bl_label = "Merge UV Seams"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'EDIT_MESH':
            return False
        obj = context.active_object
        if not obj or obj.type != 'MESH':
            return False
        return obj.data.polygons.active is not None

    def execute(self, context):
        bpy.ops.mesh.select_linked(delimit={'SEAM'})
        bpy.ops.mesh.mark_seam(clear=True)
        bpy.ops.mesh.region_to_loop()
        bpy.ops.mesh.mark_seam(clear=False)
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.mesh.select_mode(use_extend=False, use_expand=False, type='FACE')
        return {'FINISHED'}


class AutoMarkEdgesOperator(bpy.types.Operator):
    bl_idname = "mesh.solidcraft_auto_mark_edges"
    bl_label = "Auto Mark Edges"
    bl_description = "Mark CAD face boundary edges as sharp or UV seams"
    bl_options = {'REGISTER', 'UNDO'}

    mark_smart: bpy.props.BoolProperty(name="Smart Edges Marking", default=False)
    mark_sharp: bpy.props.BoolProperty(name="Mark Sharp", default=True)
    mark_seam: bpy.props.BoolProperty(name="Mark Seam", default=False)

    @classmethod
    def poll(cls, context):
        return (
            any("solidcraft_id" in obj.keys() and obj.type == 'MESH' for obj in context.selected_objects)
            or (
                context.mode == 'EDIT_MESH'
                and context.active_object
                and "solidcraft_id" in context.active_object.keys()
            )
        )

    def execute(self, context):
        prev_obj_mode = bpy.context.object.mode if bpy.context.object else 'OBJECT'

        if context.mode == 'EDIT_MESH':
            obj = context.active_object
            mesh = obj.data
            groups = mesh.get("groups")
            if not groups:
                self.report({'ERROR'}, "No CAD face groups found on mesh")
                return {'CANCELLED'}
            bm = bmesh.from_edit_mesh(mesh)
            selected_group_ids = get_selected_group_ids(groups, bm)
            if len(selected_group_ids) == 0:
                bpy.ops.object.mode_set(mode='OBJECT')
                self.mark_sharp_edges(obj, groups)
                bpy.ops.object.mode_set(mode='EDIT')
            else:
                self.mark_edges_for_selected_faces(context, selected_group_ids)
        else:
            for obj in context.selected_objects:
                if obj.type != 'MESH' or "solidcraft_id" not in obj.keys():
                    continue
                groups = obj.data.get("groups")
                if not groups:
                    continue
                bpy.ops.object.mode_set(mode='OBJECT')
                self.mark_sharp_edges(obj, groups)

        if bpy.context.object:
            bpy.ops.object.mode_set(mode=prev_obj_mode)
        return {'FINISHED'}

    def mark_edges_for_selected_faces(self, context, selected_group_ids):
        obj = context.active_object
        mesh = obj.data
        bm = bmesh.from_edit_mesh(mesh)

        boundary_edges = get_boundary_edges_for_group_ids(mesh["groups"], bm, selected_group_ids)
        for edge in boundary_edges:
            if self.mark_sharp:
                edge.smooth = False
            if self.mark_seam:
                edge.seam = True

        bmesh.update_edit_mesh(mesh)

    def mark_sharp_edges(self, obj, groups):
        mesh = obj.data
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.edges.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        all_face_boundary_edges = face_boundary_edges(groups, mesh, bm)
        split_edges = set()
        if self.mark_smart:
            loops = mesh.loops
            for vert in bm.verts:
                for edge in vert.link_edges:
                    loops_for_vert_and_edge = []
                    for face in edge.link_faces:
                        for loop in face.loops:
                            if loop.vert == vert:
                                loops_for_vert_and_edge.append(loop)
                    if len(loops_for_vert_and_edge) != 2:
                        continue
                    l1, l2 = loops_for_vert_and_edge
                    if are_normals_different(loops[l1.index].normal, loops[l2.index].normal):
                        split_edges.add(edge)

        for edge in all_face_boundary_edges:
            if self.mark_sharp and (not self.mark_smart or edge in split_edges):
                edge.smooth = False
            if self.mark_seam and (not self.mark_smart or edge in split_edges):
                edge.seam = True

        bm.to_mesh(obj.data)
        bm.free()


class PaintSolidCraftFacesOperator(bpy.types.Operator):
    bl_idname = "mesh.paint_solidcraft_faces"
    bl_label = "Paint SolidCraft Faces"
    bl_description = "Assign a unique vertex color per CAD face for quick visual inspection"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any("solidcraft_id" in obj.keys() and obj.type == 'MESH' for obj in context.selected_objects)

    def execute(self, context):
        prev_obj_mode = bpy.context.mode

        for obj in context.selected_objects:
            if obj.type != 'MESH' or "solidcraft_id" not in obj.keys():
                continue
            mesh = obj.data
            if not mesh.get("groups") or not mesh.get("face_ids"):
                continue

            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.mode_set(mode='OBJECT')

            attr_name = self.colorize_mesh(mesh)

            mat = bpy.data.materials.new(name="SolidCraftFaceColorMat")
            mat.use_nodes = True
            nodes = mat.node_tree.nodes
            nodes.clear()

            attr_node = nodes.new(type='ShaderNodeAttribute')
            attr_node.attribute_name = attr_name
            shader_node = nodes.new(type='ShaderNodeBsdfPrincipled')
            shader_node.location = (300, 0)
            output_node = nodes.new(type='ShaderNodeOutputMaterial')
            output_node.location = (600, 0)

            mat.node_tree.links.new(shader_node.inputs['Base Color'], attr_node.outputs['Color'])
            mat.node_tree.links.new(output_node.inputs['Surface'], shader_node.outputs['BSDF'])

            if obj.data.materials:
                obj.data.materials[0] = mat
            else:
                obj.data.materials.append(mat)

        if bpy.context.object:
            bpy.ops.object.mode_set(mode=map_mode(prev_obj_mode))
        return {'FINISHED'}

    def colorize_mesh(self, mesh):
        groups = mesh["groups"]
        face_ids = mesh["face_ids"]
        attr_name = "SolidCraftFaceColor"

        if attr_name in mesh.color_attributes:
            color_attr = mesh.color_attributes[attr_name]
        else:
            color_attr = mesh.color_attributes.new(name=attr_name, type='BYTE_COLOR', domain='CORNER')
        mesh.color_attributes.active_color = color_attr

        if len(groups) == 0 or len(face_ids) * 2 != len(groups):
            return attr_name

        group_idx = 0
        group_start = groups[0]
        group_count = groups[1]
        color = generate_random_color(face_ids[0])

        for poly in mesh.polygons:
            loop_start = poly.loop_start
            while group_idx + 1 < len(face_ids) and loop_start >= group_start + group_count:
                group_idx += 1
                group_start = groups[group_idx * 2]
                group_count = groups[group_idx * 2 + 1]
                color = generate_random_color(face_ids[group_idx])
            for loop_index in range(loop_start, loop_start + poly.loop_total):
                color_attr.data[loop_index].color = color

        return attr_name


def face_boundary_edges(groups, mesh, bm):
    all_edges = set()
    cur_edges = set()

    group_idx = 0
    num_groups = len(groups) // 2
    group_start = groups[0]
    group_count = groups[1]

    for poly in mesh.polygons:
        loop_start = poly.loop_start
        while group_idx + 1 < num_groups and loop_start >= group_start + group_count:
            all_edges.update(cur_edges)
            group_idx += 1
            group_start = groups[group_idx * 2]
            group_count = groups[group_idx * 2 + 1]
            cur_edges = set()

        face = bm.faces[poly.index]
        for edge in face.edges:
            if edge in cur_edges:
                cur_edges.remove(edge)
            else:
                cur_edges.add(edge)

    all_edges.update(cur_edges)
    return all_edges


def get_boundary_edges_for_group_ids(groups, bm, selected_group_ids):
    boundary_edges = set()
    for face in bm.faces:
        loop_start = face.loops[0].index
        for group_id in selected_group_ids:
            group_start = groups[group_id]
            group_count = groups[group_id + 1]
            if group_start <= loop_start < group_start + group_count:
                for edge in face.edges:
                    if edge in boundary_edges:
                        boundary_edges.remove(edge)
                    else:
                        boundary_edges.add(edge)
                break
    return boundary_edges


def get_selected_group_ids(groups, bm):
    selected_group_ids = set()
    for face in bm.faces:
        if face.select:
            loop_idx = face.loops[0].index
            for i in range(0, len(groups), 2):
                group_start = groups[i]
                group_count = groups[i + 1]
                if group_start <= loop_idx < group_start + group_count:
                    selected_group_ids.add(i)
                    break
    return selected_group_ids


def are_normals_different(normal_a, normal_b, threshold_angle_degrees=5.0):
    threshold_cosine = math.cos(math.radians(threshold_angle_degrees))
    return normal_a.dot(normal_b) < threshold_cosine


def generate_random_color(face_id):
    rng = random.Random(face_id)
    return (rng.random(), rng.random(), rng.random(), 1.0)


mode_map = {
    'EDIT_MESH': 'EDIT',
    'EDIT_CURVE': 'EDIT',
    'EDIT_SURFACE': 'EDIT',
    'EDIT_TEXT': 'EDIT',
    'EDIT_ARMATURE': 'EDIT',
    'EDIT_METABALL': 'EDIT',
    'EDIT_LATTICE': 'EDIT',
    'POSE': 'EDIT',
}


def map_mode(context_mode):
    return mode_map.get(context_mode, context_mode)
