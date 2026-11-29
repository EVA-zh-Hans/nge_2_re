import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from app.parser.tools.bind import BindArchive, BindEntry
from app.parser.tools.evs import EvsWrapper, get_number_of_parameters
from app.parser.tools.hgar import HGArchive, HGArchiveFile
from app.parser.tools.text import (
    TextArchive,
    TextEntryKey,
    decode_entry_key,
    encode_entry_key,
)
from app.pipeline.catalog import EvsOverride, TranslationCatalog
from app.pipeline.transforms import transform_evs, transform_text_archive
from app.utils.evs import (
    format_evs_context,
    get_avatar_and_exp,
    get_avatar_and_exp_ja,
)
from scripts.check import discover_translation_files
from scripts.paratranz.download import combine_evs, process_utf8_json
from scripts.paratranz.split_bind import split_bind_file
from scripts.paratranz.split_evs import split_evs_files


class StreamTransformTests(unittest.TestCase):
    def test_translation_catalog_uses_last_value_per_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            translations = root / "translations.json"
            translations.write_text(
                json.dumps(
                    [
                        {"key": "same", "translation": "first"},
                        {"key": "same", "translation": "last"},
                        {"key": "empty", "translation": ""},
                    ]
                ),
                encoding="utf-8",
            )
            evs_dir = root / "EVS"
            evs_dir.mkdir()

            catalog = TranslationCatalog.load([translations], evs_dir)

        self.assertEqual(catalog.generic, {"same": "last"})
        self.assertEqual(len(catalog.generic_conflicts), 1)

    def test_text_transform_rebuilds_shared_strings(self):
        original = "original"
        key = hashlib.md5(original.encode()).hexdigest()
        catalog = TranslationCatalog(generic={key: "translated\\nline"}, evs={})
        archive = TextArchive()
        archive.entries = [(10, 0), (20, 0)]
        archive.strings = [(1, 2, original)]

        applied = transform_text_archive(archive, "other.bin", catalog)

        self.assertEqual(applied, 2)
        self.assertEqual(archive.entries, [(10, 0), (20, 0)])
        self.assertEqual(archive.strings, [(1, 2, "translated\nline")])

    def test_evs_override_takes_precedence_over_generic_translation(self):
        original = "original"
        key = hashlib.md5(original.encode()).hexdigest()
        catalog = TranslationCatalog(
            generic={key: "generic"},
            evs={
                ("tev0101.evs", 0): EvsOverride(
                    original=original,
                    translation="scoped",
                    source="test.json",
                )
            },
        )
        wrapper = EvsWrapper()
        parameter_count = get_number_of_parameters(0x01)
        wrapper.add_entry(0x01, [0] * parameter_count, original)

        transformed, applied = transform_evs(
            wrapper.save_bytes(), "tev0101.evs", catalog
        )
        restored = EvsWrapper()
        restored.open_bytes(transformed)

        self.assertEqual(applied, 1)
        self.assertEqual(restored.entries[0][2], "scoped")
        self.assertEqual(catalog.used_evs, {("tev0101.evs", 0)})
        self.assertEqual(catalog.used_generic, set())

    def test_translation_catalog_loads_all_split_evs_subfolders_and_skips_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evs_dir = root / "EVS"
            (evs_dir / "cev").mkdir(parents=True)
            (evs_dir / "tev").mkdir(parents=True)
            (evs_dir / "cev" / "cev0100.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "cev0100.evs:000002",
                            "original": "何？\n",
                            "translation": "怎么了？\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (evs_dir / "tev" / "tev0101.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "tev0101.evs:000005",
                            "original": "何？\n",
                            "translation": "什么？\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # Legacy top-level merged file with MD5 keys should be ignored
            (evs_dir / "tev.json").write_text(
                json.dumps(
                    [
                        {
                            "key": hashlib.md5("何？\n".encode()).hexdigest(),
                            "original": "何？\n",
                            "translation": "旧译文\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            catalog = TranslationCatalog.load([], evs_dir)

        self.assertEqual(
            catalog.evs_for("cev0100.evs", 2, "何？\n"),
            "怎么了？\n",
        )
        self.assertEqual(
            catalog.evs_for("tev0101.evs", 5, "何？\n"),
            "什么？\n",
        )
        self.assertEqual(len(catalog.evs), 2)

    def test_split_evs_round_trip_escapes_newlines_and_migrates_translations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event_dir = root / "USRDIR" / "event"
            event_dir.mkdir(parents=True)

            # Build a tiny .har containing tev0101.evs and cev0100.evs
            tev_wrapper = EvsWrapper()
            tev_wrapper.add_entry(0x01, [1, 1, 0], "一行目\n二行目\n")
            cev_wrapper = EvsWrapper()
            cev_wrapper.add_entry(0x01, [2, 1, 0], "一行目\n二行目\n")

            har = HGArchive(
                1,
                [
                    HGArchiveFile(
                        None,
                        b"tev0101.evs",
                        len(tev_wrapper.save_bytes()),
                        encoded_identifier=0x1,
                        content=tev_wrapper.save_bytes(),
                    ),
                    HGArchiveFile(
                        None,
                        b"cev0100.evs",
                        len(cev_wrapper.save_bytes()),
                        encoded_identifier=0x2,
                        content=cev_wrapper.save_bytes(),
                    ),
                ],
            )
            har.save(str(event_dir / "sample.har"))

            # Existing ParaTranz dir: merged tev.json (with \\n) + split cev/cev0100.json
            src_evs = root / "src_evs"
            (src_evs / "cev").mkdir(parents=True)
            (src_evs / "tev.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "md5",
                            "original": "一行目\\n二行目\\n",
                            "translation": "第一行\\n第二行\\n",
                            "stage": 5,
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (src_evs / "cev" / "cev0100.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "cev0100.evs:000000",
                            "original": "一行目\n二行目\n",
                            "translation": "明日香第一行\n第二行\n",
                            "stage": 3,
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            out_dir = root / "downloads" / "utf8" / "refactor"
            stats = split_evs_files(
                usrdir=root / "USRDIR",
                translation_source=src_evs,
                output_dir=out_dir,
                groups=("tev", "cev"),
                clean=True,
            )

            self.assertEqual(stats["tev"]["group_hits"], 1)
            self.assertEqual(stats["cev"]["exact_hits"], 1)

            # Verify literal \\n in exported JSON before download.py normalization
            tev_raw = json.loads((out_dir / "tev" / "tev0101.json").read_text("utf-8"))
            cev_raw = json.loads((out_dir / "cev" / "cev0100.json").read_text("utf-8"))
            self.assertEqual(tev_raw[0]["original"], "一行目\\n二行目\\n")
            self.assertEqual(tev_raw[0]["translation"], "第一行\\n第二行\\n")
            self.assertEqual(tev_raw[0]["stage"], 5)
            self.assertEqual(cev_raw[0]["original"], "一行目\\n二行目\\n")
            self.assertEqual(cev_raw[0]["translation"], "明日香第一行\\n第二行\\n")
            self.assertEqual(cev_raw[0]["stage"], 3)

            # Verify download.py normalization + combine_evs + check.py discovery + TranslationCatalog
            process_utf8_json(str(root / "downloads"))
            raw_evs = root / "downloads" / "raw" / "EVS"
            (raw_evs / "tev").mkdir(parents=True)
            (raw_evs / "tev" / "tev0101.json").write_text("[]", encoding="utf-8")
            combine_evs(str(root / "downloads"))

            discovered = discover_translation_files(root / "downloads")
            discovered_names = {p.name for p, _ in discovered}
            self.assertIn("tev0101.json", discovered_names)
            self.assertIn("cev0100.json", discovered_names)

            catalog = TranslationCatalog.load([], out_dir)
            self.assertEqual(
                catalog.evs_for("tev0101.evs", 0, "一行目\n二行目\n"),
                "第一行\n第二行\n",
            )
            self.assertEqual(
                catalog.evs_for("cev0100.evs", 0, "一行目\n二行目\n"),
                "明日香第一行\n第二行\n",
            )

    def test_evs_avatar_expression_and_flags_decoding(self):
        # 0x0605 = FLAG_0x0200 | PORTRAIT_SLOT_A | exp_id 5 (真剣)
        ava_en, exp_en = get_avatar_and_exp(4, 0x0605)
        self.assertEqual((ava_en, exp_en), ("misato", "regular_uniform_serious"))

        ava_ja, exp_ja, flags = get_avatar_and_exp_ja(4, 0x0605)
        self.assertEqual(ava_ja, "葛城ミサト")
        self.assertEqual(exp_ja, "真剣")
        self.assertEqual(flags, ["FLAG_0x0200", "PORTRAIT_SLOT_A"])

        # Kaworu silhouette ID is 66 (fixed from 65)
        self.assertEqual(get_avatar_and_exp(66, 1), ("kaworu_silhouette", "black_shadow"))
        self.assertEqual(
            format_evs_context(0x01, [1, 0x0820, 0], bg_filename="f088_03a.zpt"),
            "AVA: 碇シンジ\nEXP: Ｐ真剣\nFLAG: PORTRAIT_SLOT_B\nBG: 美里家客厅（窗边/阳台） (f088_03a.zpt)",
        )
        self.assertEqual(
            format_evs_context(0x95, [0]),
            "TYPE: 選択肢 (function_149)",
        )

    def test_text_entry_key_decode_encode_round_trip(self):
        # 0x00040101: target=4 (Misato), speaker=1 (Shinji), variant=1
        key = decode_entry_key(0x00040101)
        self.assertEqual(
            key, TextEntryKey(variant_id=1, speaker_id=1, target_id=4, reserved=0)
        )
        self.assertEqual(key.to_uint32(), 0x00040101)
        self.assertEqual(encode_entry_key(speaker_id=2, target_id=1, variant_id=1), 66049)

        archive = TextArchive()
        archive.entries = [(0x00040101, 0), (0x00010201, 1)]
        archive.strings = [(1, 1, "普通です。"), (2, 1, "普通よ。")]
        reloaded = TextArchive()
        reloaded.open_bytes(archive.serialize())
        self.assertEqual(
            reloaded.decoded_entries(),
            [
                (TextEntryKey(variant_id=1, speaker_id=1, target_id=4), 0),
                (TextEntryKey(variant_id=1, speaker_id=2, target_id=1), 1),
            ],
        )

    def test_split_bind_deduplicates_annotates_context_and_integrates_with_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            t0 = TextArchive()
            t0.entries = [(encode_entry_key(1, 4, 1), 0)]
            t0.strings = [(1, 1, "普通です。\n")]

            t1 = TextArchive()
            t1.entries = [
                (encode_entry_key(1, 6, 1), 0),
                (encode_entry_key(2, 1, 1), 1),
            ]
            t1.strings = [(1, 1, "普通です。\n"), (2, 1, "普通よ。\n")]

            bind = BindArchive()
            bind.entries = [
                BindEntry(t0.serialize()),
                BindEntry(t1.serialize()),
            ]
            bind_path = root / "imtext.bin"
            bind.save(str(bind_path))

            legacy_dir = root / "legacy" / "game"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "imtext.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "old",
                            "original": "普通です。\\n",
                            "translation": "很普通。\\n",
                            "stage": 3,
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            downloads = root / "downloads"
            out_dir = downloads / "utf8" / "refactor" / "imtext"
            stats = split_bind_file(
                bind_path=bind_path,
                translation_source=root / "legacy",
                legacy_json_name="imtext.json",
                output_dir=out_dir,
                prefix="imtext",
                target_chunk_size=10,
                clean=True,
            )

            self.assertEqual(stats, {"files": 1, "entries": 2, "matched": 1, "untranslated": 1})
            rows = json.loads((out_dir / "imtext.json").read_text("utf-8"))
            self.assertEqual(rows[0]["original"], "普通です。\\n")
            self.assertEqual(rows[0]["translation"], "很普通。\\n")
            self.assertEqual(rows[0]["stage"], 3)
            self.assertIn("BLOCK: 0, 1", rows[0]["context"])
            self.assertIn("SPEAKER: 碇シンジ", rows[0]["context"])
            self.assertIn("TARGET: 葛城ミサト, 冬月コウゾウ", rows[0]["context"])

            process_utf8_json(str(downloads))
            discovered = dict(discover_translation_files(downloads))
            self.assertEqual(discovered[out_dir / "imtext.json"], "text")

            catalog = TranslationCatalog.load(
                [out_dir / "imtext.json"], downloads / "utf8" / "refactor"
            )
            self.assertEqual(catalog.generic_for("普通です。\n"), "很普通。\n")
            self.assertEqual(len(catalog.evs), 0)

    def test_root_level_promoted_layout_supported_and_deprecated_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            downloads = Path(directory) / "downloads"
            utf8 = downloads / "utf8"
            (utf8 / "tev").mkdir(parents=True)
            (utf8 / "imtext").mkdir(parents=True)
            (utf8 / "废弃" / "EVS").mkdir(parents=True)

            (utf8 / "tev" / "tev0101.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "tev0101.evs:000010",
                            "original": "テスト\\n",
                            "translation": "测试\\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (utf8 / "imtext" / "imtext_00.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "old_key",
                            "original": "普通です。\\n",
                            "translation": "很普通。\\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (utf8 / "废弃" / "EVS" / "tev.json").write_text(
                json.dumps(
                    [
                        {
                            "key": "deprecated",
                            "original": "テスト\\n",
                            "translation": "废弃译文\\n",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            process_utf8_json(str(downloads))
            discovered = dict(discover_translation_files(downloads))
            self.assertEqual(discovered[utf8 / "tev" / "tev0101.json"], "evs")
            self.assertEqual(discovered[utf8 / "imtext" / "imtext_00.json"], "text")
            self.assertNotIn(utf8 / "废弃" / "EVS" / "tev.json", discovered)

            catalog = TranslationCatalog.load(
                [utf8 / "imtext" / "imtext_00.json"], [utf8 / "tev"]
            )
            self.assertEqual(catalog.evs_for("tev0101.evs", 10, "テスト\n"), "测试\n")
            self.assertEqual(catalog.generic_for("普通です。\n"), "很普通。\n")


class HgarRoundTripTests(unittest.TestCase):
    def test_duplicate_entries_are_preserved_by_position(self):
        archive = HGArchive(
            1,
            [
                HGArchiveFile(
                    None,
                    b"same.bin",
                    5,
                    encoded_identifier=0x1234,
                    content=b"first",
                ),
                HGArchiveFile(
                    None,
                    b"same.bin",
                    6,
                    encoded_identifier=0x1234,
                    content=b"second",
                ),
                HGArchiveFile(
                    None,
                    b"f.",
                    4,
                    encoded_identifier=0x4321,
                    content=b"edge",
                ),
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            first_path = Path(directory) / "first.har"
            second_path = Path(directory) / "second.har"
            archive.save(str(first_path))
            restored = HGArchive(None, [])
            restored.open(str(first_path))
            restored.save(str(second_path))

            self.assertEqual(len(restored.files), 3)
            self.assertEqual(
                [entry.content for entry in restored.files],
                [b"first", b"second", b"edge"],
            )
            self.assertEqual(restored.files[2].short_name, b"f.")
            self.assertEqual(first_path.read_bytes(), second_path.read_bytes())


if __name__ == "__main__":
    unittest.main()
