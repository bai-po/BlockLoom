"""Creature-local PNG overrides, layered skins and a per-species library."""

import logging
from hashlib import sha256
from pathlib import Path

import bpy

from ...util.ownership import require_owned
from ...util.resources import INSTANCE
from . import creature_packs as packs
from . import creature_skin_library as library
from . import creatures
from .asset_geometry import Creation
from .creature_composite import active_keys, is_villager, merge_png
from .segmented_limbs import refresh_creature_images

MERGED = "@merged"
CUSTOM = "blockloom_skin_overrides"
UNDER = "blockloom_layer_image"
CLEAR = "@transparent"
_NAMES = dict(
    zip(
        [
            "plains",
            "desert",
            "jungle",
            "savanna",
            "snow",
            "swamp",
            "taiga",
            "armorer",
            "butcher",
            "cartographer",
            "cleric",
            "farmer",
            "fisherman",
            "fletcher",
            "leatherworker",
            "librarian",
            "mason",
            "nitwit",
            "shepherd",
            "toolsmith",
            "weaponsmith",
        ],
        [
            "平原",
            "沙漠",
            "丛林",
            "热带草原",
            "雪原",
            "沼泽",
            "针叶林",
            "盔甲匠",
            "屠夫",
            "制图师",
            "牧师",
            "农民",
            "渔夫",
            "制箭师",
            "皮匠",
            "图书管理员",
            "石匠",
            "傻子",
            "牧羊人",
            "工具匠",
            "武器匠",
        ],
        strict=True,
    )
)


def label(key):
    if key == MERGED:
        return "合并整图"
    if "/" not in key:
        return key
    folder, name = key.rsplit("/", 2)[-2:]
    if folder in {"type", "baby", "profession"} and name in _NAMES:
        return ("职业 · " if folder == "profession" else "群系 · ") + _NAMES[name]
    if folder in {"villager", "zombie_villager"} and name.startswith(folder):
        return "底肤 · " + name
    return key.split(":", 1)[-1].removeprefix("entity/")


def _token(key):
    return sha256(key.encode()).hexdigest()[:40]


def _overrides(root):
    return dict(root[CUSTOM].items()) if CUSTOM in root else {}


def _set(root, data):
    if data:
        root[CUSTOM] = data
    elif CUSTOM in root:
        del root[CUSTOM]


def reset(root, rollback):
    if CUSTOM not in root:
        return
    old = _overrides(root)
    rollback(lambda: _set(root, old))
    _set(root, {})
    for node in packs.bindings(root)[1]:
        if UNDER in node:
            rollback(lambda n=node, i=node[UNDER]: n.__setitem__(UNDER, i))
            del node[UNDER]


def _overlay(node):
    return node[packs.KEY].rsplit("/", 2)[-2] in {"type", "baby", "profession"}


def inherit(root, group):
    if CUSTOM not in root:
        return
    data = _overrides(root)
    objects, nodes = packs.bindings(group)
    for node in nodes:
        node.image = data.get(_token(node[packs.KEY]), node.image)
        if MERGED in data:
            node[UNDER] = node.image
            node.image = data[CLEAR if _overlay(node) else MERGED]
    refresh_creature_images(objects, None)


def copy_overrides(source, root, track):
    """Transfer local skin layers without reopening the user's original files."""
    images = _overrides(source)
    if not images:
        return
    for key, image in images.items():
        if not isinstance(image, bpy.types.Image):
            raise TypeError("旧生物的手动贴图缺失，未替换原实例")
        # The transparent placeholder used by merged villager skins is a
        # generated 1x1 image. Blender can persist it without a PackedFile.
        blank = (key == CLEAR and image.source == "GENERATED" and tuple(image.size) == (1, 1)
                 and image.generated_color[3] == 0)
        if not blank and not image.packed_file:
            raise ValueError("旧生物的手动贴图未打包，未替换原实例")
    require_owned(source, images.values())
    copies = {}
    for image in set(images.values()):
        copies[image] = image.copy()
        track(copies[image])
    _set(root, {key: copies[image] for key, image in images.items()})
    inherit(root, root)


def _restore_layers(objects, nodes, tx):
    for node in nodes:
        if UNDER not in node:
            continue
        old = node.image
        layer = node[UNDER]
        tx.on_rollback(lambda n=node, i=old: setattr(n, "image", i))
        tx.on_rollback(lambda n=node, i=layer: n.__setitem__(UNDER, i))
        node.image = layer
        del node[UNDER]
    refresh_creature_images(objects, tx.on_rollback)


def _change(scene, root, key, path):
    with Creation() as tx:
        tx.owner = root
        tx.domains[root] = []
        before = _overrides(root)
        tx.on_rollback(lambda: _set(root, before))
        data = before.copy()
        objects, nodes = packs.bindings(root, scene)
        if MERGED in data:
            _restore_layers(objects, nodes, tx)
            data.pop(MERGED)
            data.pop(CLEAR)
        if key == MERGED and path:
            base = active_keys(root)[0]
            underlying = [(node, node.image) for node in nodes]
            packs.replace(
                root,
                "",
                tx.track,
                rollback=tx.on_rollback,
                scene=scene,
                only=base,
                manual=path,
            )
            image = next(n.image for n in nodes if n[packs.KEY] == base)
            blank = tx.track(bpy.data.images.new("村民 · 隐藏叠层", 1, 1, alpha=True))
            blank.generated_color = (0, 0, 0, 0)
            blank.pack()
            data.update({MERGED: image, CLEAR: blank})
            for node, old in underlying:
                tx.on_rollback(lambda n=node, i=old: setattr(n, "image", i))
                tx.on_rollback(lambda n=node: n.pop(UNDER, None))
                node[UNDER] = old
                node.image = blank if _overlay(node) else image
            refresh_creature_images(objects, tx.on_rollback)
        elif key != MERGED:
            packs.replace(
                root,
                root.get(packs.PACK, ""),
                tx.track,
                rollback=tx.on_rollback,
                scene=scene,
                only=key,
                manual=path,
            )
            if path:
                data[_token(key)] = next(n.image for n in nodes if n[packs.KEY] == key)
            else:
                data.pop(_token(key), None)
        _set(root, data)
        tx.commit()


def _list(root, keys, recent, selected):
    rows = library.rows(root)
    if recent:
        rows = sorted(
            (r for r in rows if r["recent"]), key=lambda r: r["recent"], reverse=True
        )
    return {
        "skin_owner": root[INSTANCE],
        "skin_slots": [{"identifier": k, "label": label(k)} for k in keys],
        "skin_rows": [
            {
                "identifier": row["identifier"],
                "label": row["label"] + " · " + label(row["key"]),
            }
            for row in rows
        ],
        "skin_recent": recent,
        "skin_selected": selected,
        "previews": [
            {"identifier": "mobskin:" + row["identifier"], "path": row["path"]}
            for row in rows
        ],
    }


def execute(scene, options):
    root = creatures.find_instance(scene, options["instance"])
    if creatures.needs_upgrade(root):
        raise ValueError("请先升级所选生物资源")
    action = options["action"].removeprefix("MOB_SKIN_")
    species = root.get("blockloom_creature_key", "").removeprefix("baby_")
    sources = {n[packs.KEY]: n.get(packs.ORIGINAL) for n in packs.bindings(root)[1]}
    keys = sorted(
        sources,
        key=lambda k: (k.rsplit("/", 1)[-1] not in {species, species + "_baby"}, k),
    )
    current = []
    item = None
    if is_villager(root):
        current = active_keys(root)
        keys = [*current, MERGED, *(k for k in keys if k not in current)]
    key = options.get("key", "")
    ident = options.get("skin_id", "")
    recent = bool(options.get("recent"))
    message = "已刷新生物皮肤库"
    if action == "APPLY":
        item = library.resolve(root, ident)
        key = item["key"]
    if action in {"APPLY", "FILE", "ADD", "RESET"} and key not in keys:
        raise ValueError("请选择当前生物的贴图槽")
    if action in {"APPLY", "FILE", "ADD"}:
        path = Path(
            item["path"] if item else bpy.path.abspath(options["path"])
        ).resolve()
        if not path.is_file() or path.suffix.lower() != ".png":
            raise ValueError("请选择生物 PNG 贴图")
        with path.open("rb") as stream:
            head = stream.read(24)
        if (
            len(head) != 24
            or head[:8] != b"\x89PNG\r\n\x1a\n"
            or not all(
                0 < int.from_bytes(head[i : i + 4], "big") <= 8192 for i in (16, 20)
            )
        ):
            raise ValueError("需要有效 PNG，宽高不能超过 8192")
        if action == "ADD":
            ref = sources[current[0] if key == MERGED else key]
            if (
                ref is None
                or int.from_bytes(head[16:20], "big") * ref.size[1]
                != int.from_bytes(head[20:24], "big") * ref.size[0]
            ):
                raise ValueError("贴图宽高比与当前槽不符，未加入皮肤库")
            ident = library.add(root, key, str(path))
            recent = False
            message = "已加入生物皮肤库"
        else:
            _change(scene, root, key, path)
            message = "已应用 · " + label(key)
            if action == "APPLY":
                try:
                    library.mark_used(root, ident)
                except (OSError, ValueError, RuntimeError):
                    logging.getLogger(__name__).warning(
                        "无法更新最近使用", exc_info=True
                    )
                    message += "（未更新最近使用）"
    elif action == "RESET":
        _change(scene, root, key, None)
        message = "已恢复分层" if key == MERGED else "已恢复 · " + label(key)
    elif action == "MERGE":
        if not is_villager(root) or MERGED in _overrides(root):
            raise ValueError("请先选择分层状态的村民")
        ident = library.save(
            root,
            MERGED,
            "村民 · " + "-".join(label(k).split(" · ")[-1] for k in current),
            merge_png(root),
        )
        recent = False
        message = "当前村民搭配已合并为 PNG 并入库"
    elif action == "REMOVE":
        library.remove(root, ident)
        message = "已移除库内副本"
    elif action != "LIST":
        raise ValueError("未知生物皮肤操作")
    try:
        result = _list(root, keys, recent, ident)
    except (OSError, RuntimeError, ValueError):
        if action == "LIST":
            raise
        return {"message": message + "，列表需重新刷新"}
    return {**result, "message": message}
