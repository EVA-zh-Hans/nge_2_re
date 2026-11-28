"""Export BIND/TEXT archives (imtext.bin, btimtext.bin) as ParaTranz JSON chunks.

Extracts all translatable strings strictly from the original ``USRDIR`` BIND
archives, deduplicates globally while preserving BIND sub-block order, groups
consecutive sub-blocks into balanced chunk files (never splitting a sub-block
across files), and annotates every entry's ``context`` with:

- ``BLOCK``: BIND sub-block index(es) where the string appears
- ``SPEAKER``: Speaker character name(s) decoded from ``TEXT`` ``entry_unknown``
- ``TARGET``: Conversation target character name(s) decoded from ``entry_unknown``

Existing translations and ParaTranz stages are migrated from
``temp/downloads/downloaded.zip`` (or an unpacked ``utf8/game`` directory).
Newlines in ``original`` and ``translation`` are escaped as literal ``\\n`` to
match ParaTranz's historical format.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path

from app.parser.tools.bind import BindArchive
from app.parser.tools.text import TextArchive, decode_entry_key
from app.utils.evs import AVATAR_NAMES_JA

ROOT = Path(__file__).resolve().parents[2]
MAIN_CHARACTER_IDS = frozenset(range(1, 17))


def is_translatable_original(text: str | None) -> bool:
    return bool(text and text.strip() and not text.isascii())


def unescape_paratranz_newlines(text: str) -> str:
    return text.replace("\\n", "\n")


def escape_paratranz_newlines(text: str) -> str:
    return text.replace("\n", "\\n")


def _format_character_list(ids: set[int], *, empty_label: str | None = None) -> str | None:
    if not ids:
        return empty_label
    non_zero = sorted(i for i in ids if i != 0)
    if not non_zero:
        return empty_label
    if set(non_zero) == MAIN_CHARACTER_IDS:
        return "全員 (1..16)"
    names: list[str] = []
    for cid in non_zero:
        if cid == 254:
            names.append("汎用対象(254)")
        else:
            names.append(AVATAR_NAMES_JA.get(cid, f"ID({cid})"))
    return ", ".join(names)


def format_bind_context(blocks: set[int], speakers: set[int], targets: set[int]) -> str:
    block_str = ", ".join(str(b) for b in sorted(blocks))

    lines = [f"BLOCK: {block_str}"]
    speaker_str = _format_character_list(speakers, empty_label="ナレーション/汎用")
    if speaker_str:
        lines.append(f"SPEAKER: {speaker_str}")
    target_str = _format_character_list(targets, empty_label=None)
    if target_str:
        lines.append(f"TARGET: {target_str}")
    return "\n".join(lines)


def load_existing_bind_translations(
    source: Path,
    filename: str,
) -> dict[str, tuple[str, int]]:
    """Load existing ``original -> (translation, stage)`` from zip or dir."""
    mapping: dict[str, tuple[str, int]] = {}

    def _ingest(items: list[dict]) -> None:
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
            if not translation_str:
                continue
            stage = item.get("stage", 0)
            if not isinstance(stage, int):
                stage = 1
            prev = mapping.get(original)
            if prev is None or stage > prev[1]:
                mapping[original] = (translation_str, stage)

    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as zf:
            for name in sorted(zf.namelist()):
                if not name.endswith(".json"):
                    continue
                if name == f"utf8/game/{filename}" or name.startswith(
                    f"utf8/refactor/{Path(filename).stem}/"
                ):
                    data = json.loads(zf.read(name).decode("utf-8"))
                    if isinstance(data, list):
                        _ingest(data)
    elif source.is_dir():
        candidates = [source / filename, source / "game" / filename]
        stem_dir = source / Path(filename).stem
        if stem_dir.is_dir():
            candidates.extend(sorted(stem_dir.glob("*.json")))
        for path in candidates:
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    _ingest(data)
    else:
        raise FileNotFoundError(f"translation source not found: {source}")

    return mapping


def split_bind_file(
    bind_path: Path,
    translation_source: Path,
    legacy_json_name: str,
    output_dir: Path,
    prefix: str,
    target_chunk_size: int = 1600,
    min_chunk_size: int = 800,
    clean: bool = False,
) -> dict[str, int]:
    """Export one BIND archive into block-aligned deduplicated JSON chunk(s)."""
    if not bind_path.is_file():
        raise FileNotFoundError(f"BIND archive not found: {bind_path}")

    existing = load_existing_bind_translations(translation_source, legacy_json_name)
    archive = BindArchive()
    archive.open(str(bind_path))

    first_block: dict[str, int] = {}
    meta: dict[str, dict[str, set[int]]] = defaultdict(
        lambda: {"blocks": set(), "speakers": set(), "targets": set()}
    )

    for block_index, entry in enumerate(archive.entries):
        if not entry.content.startswith(b"TEXT"):
            continue
        text_archive = TextArchive()
        text_archive.open_bytes(entry.content)

        str_speakers: dict[int, set[int]] = defaultdict(set)
        str_targets: dict[int, set[int]] = defaultdict(set)
        for entry_unknown, string_index in text_archive.entries:
            decoded = decode_entry_key(entry_unknown)
            str_speakers[string_index].add(decoded.speaker_id)
            str_targets[string_index].add(decoded.target_id)

        for string_index, (_, _, text) in enumerate(text_archive.strings):
            if not is_translatable_original(text):
                continue
            assert text is not None
            if text not in first_block:
                first_block[text] = block_index
            info = meta[text]
            info["blocks"].add(block_index)
            info["speakers"].update(str_speakers[string_index])
            info["targets"].update(str_targets[string_index])

    by_block: dict[int, list[str]] = defaultdict(list)
    for text, block_index in first_block.items():
        by_block[block_index].append(text)

    if clean and output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Group consecutive BIND sub-blocks into balanced chunks without splitting a block
    chunk_groups: list[tuple[int, int, list[str]]] = []
    if target_chunk_size <= 0 or len(first_block) <= target_chunk_size:
        all_blocks = sorted(by_block)
        if all_blocks:
            all_texts = [t for b in all_blocks for t in by_block[b]]
            chunk_groups.append((all_blocks[0], all_blocks[-1], all_texts))
    else:
        cur_start: int | None = None
        cur_end = 0
        cur_texts: list[str] = []
        for block_index in sorted(by_block):
            block_texts = by_block[block_index]
            if cur_start is None:
                cur_start = cur_end = block_index
                cur_texts = list(block_texts)
            elif (
                len(cur_texts) + len(block_texts) > target_chunk_size
                and len(cur_texts) >= min_chunk_size
            ):
                chunk_groups.append((cur_start, cur_end, cur_texts))
                cur_start = cur_end = block_index
                cur_texts = list(block_texts)
            else:
                cur_end = block_index
                cur_texts.extend(block_texts)
        if cur_start is not None:
            chunk_groups.append((cur_start, cur_end, cur_texts))

    matched = 0
    untranslated = 0
    for chunk_index, (start_block, end_block, texts) in enumerate(chunk_groups):
        rows: list[dict] = []
        for original in texts:
            hit = existing.get(original)
            if hit is not None:
                translation, stage = hit
                matched += 1
            else:
                translation, stage = "", 0
                untranslated += 1
            info = meta[original]
            rows.append(
                {
                    "key": hashlib.md5(original.encode()).hexdigest(),
                    "original": escape_paratranz_newlines(original),
                    "translation": escape_paratranz_newlines(translation),
                    "stage": stage,
                    "context": format_bind_context(
                        info["blocks"], info["speakers"], info["targets"]
                    ),
                }
            )

        if len(chunk_groups) == 1:
            filename = f"{prefix}.json"
        else:
            filename = f"{prefix}_{chunk_index:02d}_b{start_block:04d}_{end_block:04d}.json"
        target_path = output_dir / filename
        target_path.write_text(
            json.dumps(rows, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )

    return {
        "files": len(chunk_groups),
        "entries": len(first_block),
        "matched": matched,
        "untranslated": untranslated,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export imtext.bin and btimtext.bin into block-aligned ParaTranz JSON chunks."
    )
    parser.add_argument(
        "--usrdir",
        type=Path,
        default=ROOT / "temp/ULJS00064/PSP_GAME/USRDIR",
        help="Extracted PSP_GAME/USRDIR directory",
    )
    parser.add_argument(
        "--translations",
        type=Path,
        default=ROOT / "temp/downloads/downloaded.zip",
        help="ParaTranz downloaded.zip or utf8 directory for migrating translations",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "temp/paratranz/refactor",
        help="Output root directory (writes imtext/ and btimtext/ subfolders)",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=1600,
        help="Target maximum entries per chunk file for imtext.bin (default: 1600)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing target imtext/ and btimtext/ subfolders before exporting",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    targets = (
        ("imtext", Path("game/imtext.bin"), "imtext.json", args.chunk_size),
        ("btimtext", Path("btl/btimtext.bin"), "btimtext.json", 0),
    )
    for prefix, rel_path, legacy_name, chunk_size in targets:
        stats = split_bind_file(
            bind_path=args.usrdir / rel_path,
            translation_source=args.translations,
            legacy_json_name=legacy_name,
            output_dir=args.output / prefix,
            prefix=prefix,
            target_chunk_size=chunk_size,
            clean=args.clean,
        )
        print(
            f"  {prefix + '/':10s} files={stats['files']:2d} entries={stats['entries']:5d} "
            f"(matched={stats['matched']}, untranslated={stats['untranslated']})"
        )


if __name__ == "__main__":
    main()
