"""Swap creature image samplers while preserving their native animated shaders."""

import bpy
from bpy.types import NodeTree, Scene, ShaderNodeGroup, ShaderNodeTexImage

KEY = "blockloom_creature_texture"
ORIGINAL = "blockloom_creature_original"
PACK = "oxal_mc_studio_pack_digest"


def _samplers(tree: NodeTree | None, seen: set[NodeTree]):
    if tree is None or tree in seen:
        return
    seen.add(tree)
    for node in tree.nodes:
        if isinstance(node, ShaderNodeGroup):
            yield from _samplers(node.node_tree, seen)
        elif isinstance(node, ShaderNodeTexImage) and node.get(KEY):
            yield node


def bindings(collection, scene=None):
    objects = [obj for obj in collection.all_objects if obj.type == "MESH"]
    meshes = {obj.data for obj in objects}
    materials = {
        slot.material for obj in objects for slot in obj.material_slots if slot.material
    }
    trees = set()
    samplers = [node for mat in materials for node in _samplers(mat.node_tree, trees)]
    if scene is not None:
        from ...util.ownership import require_no_external_users

        require_no_external_users(scene, collection, meshes | materials | trees)
    return objects, samplers


def replace(
    collection,
    digest,
    track,
    *,
    rollback=None,
    scene: Scene | None = None,
    only=None,
    manual=None,
):
    from .assets import texture_pack_path

    if rollback is not None and scene is None:
        raise ValueError("切换生物材质包时缺少目标场景")
    objects, samplers = bindings(collection, scene)
    if only is not None:
        samplers = [node for node in samplers if node[KEY] == only]
        if not samplers:
            raise ValueError("当前生物已没有该贴图槽，请刷新")
    images = {}
    count = 0
    for node in samplers:
        baseline = node.get(ORIGINAL)
        if not isinstance(baseline, bpy.types.Image):
            # This is invalid asset data, not an invalid argument type.
            raise ValueError("缺少生物原始贴图：" + node[KEY])  # noqa: TRY004
        target = baseline
        if digest or manual is not None:
            path = (
                manual if manual is not None else texture_pack_path(digest, node[KEY])
            )
            if manual is not None and not path.is_file():
                raise ValueError("所选生物贴图已移除")
            if path.is_file():
                colorspace = baseline.colorspace_settings
                if colorspace is None:
                    raise ValueError("缺少生物原始贴图色彩空间：" + baseline.name)
                key = (path, colorspace.name, baseline.alpha_mode)
                if key not in images:
                    image = bpy.data.images.load(str(path), check_existing=False)
                    track(image)
                    if not all(image.size) or image.file_format != "PNG":
                        raise ValueError("生物材质包贴图无法解码：" + str(path))
                    if (
                        manual is not None
                        and image.size[0] * baseline.size[1]
                        != image.size[1] * baseline.size[0]
                    ):
                        raise ValueError(
                            f"贴图宽高比应与原图 {baseline.size[0]}×{baseline.size[1]} 一致"
                        )
                    if image.colorspace_settings is None:
                        raise ValueError("缺少材质包贴图色彩空间：" + image.name)
                    image.colorspace_settings.name = key[1]
                    image.alpha_mode = key[2]
                    image.pack()
                    images[key] = image
                target = images[key]
        if node.image != target:
            if rollback is not None:
                rollback(lambda n=node, old=node.image: setattr(n, "image", old))
            node.image = target
            count += 1
    if count:
        from .segmented_limbs import refresh_creature_images

        refresh_creature_images(objects, rollback)
    return count
