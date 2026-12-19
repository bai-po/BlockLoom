"""blockloom.creature.skin v1 — private PNG copies per species and texture key.

Each import owns a fresh copy of a selected or in-memory PNG. The ID binds
its immutable metadata, including the content digest. Only the manifest's
mtime changes on use, so unrelated entries never share a writable index.
"""

import hashlib
import json
import os
import re
import stat
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import bpy

from .assets import user_library

_FORMAT = "blockloom.creature.skin.v1"
_UNUSED = 946684800_000_000_000  # 2000-01-01, representable on FAT as well.
_MAX_BYTES = 320 * 1024 * 1024


def _plain(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    linked = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    valid = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if linked or not valid:
        raise ValueError(f"皮肤路径含链接或类型异常：{path}")
    return info


def _text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\0" in value
        or len(value) > 1024
    ):
        raise ValueError("生物种类、贴图槽或皮肤名称无效")
    return value


def _folder(root, *, create: bool = False) -> tuple[Path, str]:
    species = _text(root.get("blockloom_creature_key"))
    library = user_library().absolute()
    for parent in (*reversed(library.parents), library):
        _plain(parent, directory=True)
    folder = (
        library / "creature_skins" / hashlib.sha256(species.encode()).hexdigest()[:32]
    )
    for directory in (folder.parent, folder):
        if create:
            directory.mkdir(exist_ok=True)
        _plain(directory, directory=True)
    return folder, species


def _read(path: Path, limit: int) -> bytes:
    info = _plain(path)
    if info.st_size > limit:
        raise ValueError("皮肤库文件过大")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("皮肤文件已被替换")
        data = stream.read(info.st_size + 1)
    if len(data) != info.st_size:
        raise ValueError("读取期间皮肤文件发生变化")
    return data


def _decode(path: Path, data: bytes) -> None:
    if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not data.endswith(
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    ):
        raise ValueError("请选择完整的 PNG 皮肤")
    size = int.from_bytes(data[16:20]), int.from_bytes(data[20:24])
    if not all(0 < side <= 8192 for side in size):
        raise ValueError("皮肤尺寸超出支持范围")
    try:
        image = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError as exc:
        raise ValueError("皮肤 PNG 解码失败") from exc
    try:
        if tuple(image.size) != size or not image.has_data:
            raise ValueError("皮肤 PNG 解码失败")
    finally:
        bpy.data.images.remove(image)


def _identifier(manifest: bytes) -> str:
    return hashlib.sha256(manifest).hexdigest()[:32]


def _write(stack: ExitStack, path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stack.callback(path.unlink, missing_ok=True)
        stream.write(data)


def save(root, key: str, name: str, data: bytes) -> str:
    """Store an independent PNG. '@merged' is the villager composite slot."""
    if not isinstance(data, bytes) or len(data) > _MAX_BYTES:
        raise ValueError("皮肤 PNG 数据无效或过大")
    key, label = _text(key), _text(name).strip()
    folder, species = _folder(root, create=True)
    manifest = json.dumps(
        [_FORMAT, species, key, label, uuid4().hex, hashlib.sha256(data).hexdigest()],
        ensure_ascii=False,
    ).encode()
    identifier = _identifier(manifest)
    image = folder / f"{identifier}.png"
    record = folder / f"{identifier}.json"
    with ExitStack() as rollback:
        _write(rollback, image, data)
        _decode(image, data)
        _write(rollback, record, manifest)
        os.utime(record, ns=(_UNUSED, _UNUSED))
        rollback.pop_all()
    return identifier


def add(root, key: str, path: str) -> str:
    source = Path(bpy.path.abspath(path)).absolute()
    if source.suffix.lower() != ".png":
        raise ValueError("请选择 PNG 皮肤")
    for parent in reversed(source.parents):
        _plain(parent, directory=True)
    return save(root, key, source.stem, _read(source, _MAX_BYTES))


def _entry(
    folder: Path, species: str, identifier: str, *, verify: bool
) -> dict[str, str]:
    if not re.fullmatch("[0-9a-f]{32}", identifier):
        raise ValueError("无效的生物皮肤标识")
    record = folder / f"{identifier}.json"
    image = folder / f"{identifier}.png"
    manifest = _read(record, 32768)
    if _identifier(manifest) != identifier:
        raise ValueError("生物皮肤记录已被修改")
    values = json.loads(manifest.decode())
    if (
        not isinstance(values, list)
        or len(values) != 6
        or values[:2] != [_FORMAT, species]
    ):
        raise ValueError("生物皮肤记录不匹配")
    _plain(image)
    if verify and hashlib.sha256(_read(image, _MAX_BYTES)).hexdigest() != values[5]:
        raise ValueError("皮肤库副本已被修改，请重新导入")
    modified = _plain(record).st_mtime_ns
    return {
        "identifier": identifier,
        "label": _text(values[3]),
        "key": _text(values[2]),
        "path": str(image),
        "recent": f"{modified:020d}" if modified > _UNUSED else "",
    }


def rows(root) -> list[dict[str, str]]:
    """List metadata without loading image pixels or hashing the whole library."""
    try:
        folder, species = _folder(root)
    except FileNotFoundError:
        return []
    result = []
    for record in folder.glob("*.json"):
        try:
            result.append(_entry(folder, species, record.stem, verify=False))
        except (FileNotFoundError, ValueError):
            # A stale, foreign or half-written entry must not hide other skins.
            continue
    return sorted(result, key=lambda row: (row["label"].casefold(), row["identifier"]))


def resolve(root, identifier: str) -> dict[str, str]:
    try:
        return _entry(*_folder(root), identifier, verify=True)
    except FileNotFoundError as exc:
        raise ValueError("皮肤库条目已失效，请刷新") from exc


def mark_used(root, identifier: str) -> None:
    record = Path(resolve(root, identifier)["path"]).with_suffix(".json")
    now = time.time_ns()
    os.utime(record, ns=(now, now))


def remove(root, identifier: str) -> None:
    image = Path(resolve(root, identifier)["path"])
    image.unlink()
    image.with_suffix(".json").unlink()
