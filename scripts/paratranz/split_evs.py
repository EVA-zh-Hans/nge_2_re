"""Export all EVS scripts as unified per-EVS ParaTranz JSON files.

Extracts dialogue structure strictly from the original game ``.evs`` files under
``USRDIR/**/*.har`` (both ``event/`` and ``btl/``) and writes single-level group
folders:

    a/, b2a/, b2s/, ba/, bb/, bk/, bs/, cev/, d/, e/, f/, levent/, n/, tev/

Existing ParaTranz translations are used only to populate ``translation`` and
``stage`` (preferring exact ``(evs_name, entry_index)`` matches first, then
same-group merged translations, then cross-EVS fallbacks).

Newlines in ``original`` and ``translation`` are escaped as literal ``\\n`` to
stay consistent with historical ParaTranz JSON files (``tev.json``,
``free/info.json``, etc.), while ``context`` keeps normal multiline ``\n``.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from app.parser.tools.evs import HAS_CONTENT_SECTION, EvsWrapper
from app.parser.tools.hgar import HGArchive
from app.pipeline.transforms import decompress_hgar_entry
from app.utils.evs import format_evs_context

ROOT = Path(__file__).resolve().parents[2]
ALL_GROUPS = (
    "a",
    "b2a",
    "b2s",
    "ba",
    "bb",
    "bk",
    "bs",
    "cev",
    "d",
    "e",
    "f",
    "levent",
    "n",
    "tev",
)
AUX_FALLBACK_DIRS = frozenset({"imtext", "btimtext", "game", "free"})


@dataclass(frozen=True)
class MigratedTranslation:
    original: str
    translation: str
    stage: int


def is_translatable_original(text: str | None) -> bool:
    return bool(text and text.strip() and not text.isascii())


def unescape_paratranz_newlines(text: str) -> str:
    return text.replace("\\n", "\n")


def escape_paratranz_newlines(text: str) -> str:
    return text.replace("\n", "\\n")


def classify_evs_group(evs_name: str) -> str:
    lower = evs_name.lower()
    if lower.startswith("le"):
        return "levent"
    match = re.match(r"^([a-z]+(?:2[a-z])?)", lower)
    return match.group(1) if match else "other"


def format_entry_context(entry_type: int, parameters: list[int]) -> str:
    return format_evs_context(entry_type, parameters)


def _normalized_short_name(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("ascii").rstrip(" \t\r\n\0")
    return value.rstrip(" \t\r\n\0")


def _parse_split_key(item: dict, fallback_evs_name: str) -> tuple[str, int] | None:
    key = item.get("key")
    if isinstance(key, str) and ":" in key:
        name_part, index_part = key.rsplit(":", 1)
        try:
            idx = int(index_part)
        except ValueError:
            return None
        if idx >= 0:
            evs_name = name_part.lower()
            if not evs_name.endswith(".evs"):
                evs_name += ".evs"
            return evs_name, idx
    entry_index = item.get("entry_index")
    if entry_index is not None:
        try:
            idx = int(entry_index)
        except (TypeError, ValueError):
            return None
        if idx >= 0:
            return fallback_evs_name.lower(), idx
    return None


def load_existing_translations(
    source: Path,
) -> tuple[
    dict[tuple[str, int], MigratedTranslation],
    dict[str, dict[str, tuple[str, int]]],
    dict[str, tuple[str, int]],
]:
    """Load existing translations from a ParaTranz zip or ``utf8`` / ``utf8/EVS`` dir.

    Returns ``(by_position, by_group, fallback)`` with real newlines.
    """
    by_position: dict[tuple[str, int], MigratedTranslation] = {}
    by_group: dict[str, dict[str, tuple[str, int]]] = defaultdict(dict)
    evs_fallback: dict[str, tuple[str, int]] = {}
    aux_fallback: dict[str, tuple[str, int]] = {}
    known_groups = set(ALL_GROUPS)

    def _normalize_rel_parts(rel_parts: tuple[str, ...]) -> tuple[str, tuple[str, ...]] | None:
        parts = rel_parts
        if parts and parts[0] == "utf8":
            parts = parts[1:]
        if not parts:
            return None
        if parts[0] == "废弃":
            parts = parts[1:]
        if not parts:
            return None
        if parts[0] in ("EVS", "refactor"):
            parts = parts[1:]
        if not parts:
            return None
        if parts[0] in AUX_FALLBACK_DIRS:
            return "aux", parts
        if len(parts) == 1 or parts[0] in known_groups:
            return "evs", parts
        return None

    def _ingest(rel_parts: tuple[str, ...], items: list[dict]) -> None:
        normalized = _normalize_rel_parts(rel_parts)
        if normalized is None:
            return
        kind, parts = normalized
        is_split = kind == "evs" and len(parts) > 1
        stem = Path(parts[-1]).stem
        group = parts[0] if is_split else stem
        fallback_evs_name = stem if stem.lower().endswith(".evs") else f"{stem}.evs"

        for item in items:
            if not isinstance(item, dict):
                continue
            original = item.get("original")
            if not isinstance(original, str) or not original:
                continue
            original = unescape_paratranz_newlines(original)

            translation = item.get("translation")
            translation_str = (
                unescape_paratranz_newlines(translation)
                if isinstance(translation, str)
                else ""
            )
            stage = item.get("stage", 0)
            if not isinstance(stage, int):
                stage = 1 if translation_str else 0

            if not translation_str:
                continue

            if kind == "aux":
                prev_aux = aux_fallback.get(original)
                if prev_aux is None or stage > prev_aux[1]:
                    aux_fallback[original] = (translation_str, stage)
                continue

            if is_split:
                pos_key = _parse_split_key(item, fallback_evs_name)
                if pos_key is not None:
                    prev_pos = by_position.get(pos_key)
                    if prev_pos is None or stage >= prev_pos.stage:
                        by_position[pos_key] = MigratedTranslation(
                            original=original,
                            translation=translation_str,
                            stage=stage,
                        )

            prev_group = by_group[group].get(original)
            if prev_group is None or stage > prev_group[1]:
                by_group[group][original] = (translation_str, stage)

            prev_fb = evs_fallback.get(original)
            if prev_fb is None or stage > prev_fb[1]:
                evs_fallback[original] = (translation_str, stage)

    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as zf:
            for name in sorted(zf.namelist()):
                if not name.startswith("utf8/") or not name.endswith(".json"):
                    continue
                rel_parts = tuple(name.split("/"))
                data = json.loads(zf.read(name).decode("utf-8"))
                if isinstance(data, list):
                    _ingest(rel_parts, data)
    elif source.is_dir():
        for path in sorted(source.rglob("*.json")):
            rel_parts = path.relative_to(source).parts
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                _ingest(rel_parts, data)
    else:
        raise FileNotFoundError(f"translation source not found: {source}")

    fallback = {**aux_fallback, **evs_fallback}
    return by_position, dict(by_group), fallback


def split_evs_files(
    usrdir: Path,
    translation_source: Path,
    output_dir: Path,
    groups: tuple[str, ...] = ALL_GROUPS,
    clean: bool = False,
) -> dict[str, dict[str, int]]:
    """Export per-EVS JSON files into ``output_dir/<group>/<evs_stem>.json``."""
    if not usrdir.is_dir():
        raise FileNotFoundError(f"USRDIR directory not found: {usrdir}")

    har_paths = sorted(usrdir.rglob("*.har"))
    if not har_paths:
        raise FileNotFoundError(f"no .har archives found under: {usrdir}")

    by_position, by_group, fallback = load_existing_translations(translation_source)
    selected_groups = set(groups)

    if clean and output_dir.exists():
        for group in selected_groups:
            group_path = output_dir / group
            if group_path.is_dir():
                shutil.rmtree(group_path)

    output_dir.mkdir(parents=True, exist_ok=True)

    stats: dict[str, dict[str, int]] = {}
    seen_evs: dict[str, tuple[str, bytes]] = {}

    for har_path in har_paths:
        har_rel = har_path.relative_to(usrdir).as_posix()
        archive = HGArchive(None, [])
        archive.open(str(har_path))
        for entry in archive.files:
            short_name = _normalized_short_name(entry.short_name)
            lower_name = short_name.lower()
            if not lower_name.endswith(".evs"):
                continue

            group = classify_evs_group(lower_name)
            if group not in selected_groups:
                continue

            content = (
                decompress_hgar_entry(entry.content)
                if entry.is_compressed
                else entry.content
            )
            previous = seen_evs.get(lower_name)
            if previous is not None:
                prev_har, prev_content = previous
                if prev_content == content:
                    continue
                raise ValueError(
                    f"conflicting duplicate EVS filename {lower_name}: {prev_har} vs {har_rel}"
                )
            seen_evs[lower_name] = (har_rel, content)
            wrapper = EvsWrapper()
            wrapper.open_bytes(content)

            group_map = by_group.get(group, {})
            rows: list[dict] = []
            exact_hits = 0
            group_hits = 0
            fallback_hits = 0
            untranslated = 0

            for entry_index, (entry_type, parameters, original) in enumerate(
                wrapper.entries
            ):
                if entry_type not in HAS_CONTENT_SECTION:
                    continue
                if not is_translatable_original(original):
                    continue
                assert original is not None

                pos_match = by_position.get((lower_name, entry_index))
                if pos_match is not None and pos_match.original == original:
                    translation, stage = pos_match.translation, pos_match.stage
                    exact_hits += 1
                else:
                    group_match = group_map.get(original)
                    if group_match is not None:
                        translation, stage = group_match
                        group_hits += 1
                    else:
                        fb_match = fallback.get(original)
                        if fb_match is not None:
                            translation, stage = fb_match
                            fallback_hits += 1
                        else:
                            translation, stage = "", 0
                            untranslated += 1

                rows.append(
                    {
                        "key": f"{lower_name}:{entry_index:06d}",
                        "original": escape_paratranz_newlines(original),
                        "translation": escape_paratranz_newlines(translation),
                        "stage": stage,
                        "context": format_entry_context(entry_type, parameters),
                    }
                )

            if not rows:
                continue

            group_dir = output_dir / group
            group_dir.mkdir(parents=True, exist_ok=True)
            stem = lower_name[:-4] if lower_name.endswith(".evs") else lower_name
            target = group_dir / f"{stem}.json"
            target.write_text(
                json.dumps(rows, ensure_ascii=False, indent=4) + "\n",
                encoding="utf-8",
            )

            group_stats = stats.setdefault(
                group,
                {
                    "files": 0,
                    "entries": 0,
                    "exact_hits": 0,
                    "group_hits": 0,
                    "fallback_hits": 0,
                    "untranslated": 0,
                },
            )
            group_stats["files"] += 1
            group_stats["entries"] += len(rows)
            group_stats["exact_hits"] += exact_hits
            group_stats["group_hits"] += group_hits
            group_stats["fallback_hits"] += fallback_hits
            group_stats["untranslated"] += untranslated

    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export all EVS scripts as unified per-EVS ParaTranz JSON files."
    )
    parser.add_argument(
        "--usrdir",
        type=Path,
        default=ROOT / "temp/ULJS00064/PSP_GAME/USRDIR",
        help="Extracted PSP_GAME/USRDIR directory containing event/ and btl/ .har files",
    )
    parser.add_argument(
        "--translations",
        type=Path,
        default=ROOT / "temp/downloads/downloaded.zip",
        help="ParaTranz downloaded.zip or utf8/EVS directory for migrating translations",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "temp/paratranz/refactor",
        help="Output directory where <group>/<evs>.json subfolders are written",
    )
    parser.add_argument(
        "--groups",
        nargs="+",
        default=list(ALL_GROUPS),
        help="EVS groups to export (default: all 14 groups including ba, bk, d, cev)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing target group subfolders before exporting",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    stats = split_evs_files(
        usrdir=args.usrdir,
        translation_source=args.translations,
        output_dir=args.output,
        groups=tuple(args.groups),
        clean=args.clean,
    )
    total_files = sum(item["files"] for item in stats.values())
    total_entries = sum(item["entries"] for item in stats.values())
    total_untranslated = sum(item["untranslated"] for item in stats.values())
    for group in sorted(stats):
        item = stats[group]
        print(
            f"  {group + '/':8s} files={item['files']:3d} entries={item['entries']:4d} "
            f"(exact={item['exact_hits']}, group={item['group_hits']}, "
            f"fallback={item['fallback_hits']}, untranslated={item['untranslated']})"
        )
    print(
        f"Exported {total_files} files ({total_entries} entries, "
        f"{total_untranslated} untranslated) to {args.output}"
    )


if __name__ == "__main__":
    main()
