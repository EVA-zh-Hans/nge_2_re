import struct
import unittest

from app.elf_patch.patcher import TranslationEntry, TranslationHeader


class EbtransCompactFormatTests(unittest.TestCase):
    def test_round_trip_compact_stream(self):
        entries = [
            TranslationEntry(0x089D544C, 7, b"\x82\xa0\x82\xa2\x82\xa4\x00"),
            TranslationEntry(0x089D5500, 4, b"TEST"),
            TranslationEntry(0x08A5489C, 1, b"\x00"),
        ]
        blob = TranslationHeader(len(entries)).to_bytes() + b"".join(
            entry.to_bytes() for entry in entries
        )

        # Compact size: 4B count + 3*6B entry headers + (7+4+1)B payload = 34 bytes
        self.assertEqual(len(blob), 4 + 3 * 6 + 12)

        header = TranslationHeader.from_bytes(blob)
        self.assertEqual(header.num, len(entries))

        pos = 4
        decoded = []
        for _ in range(header.num):
            entry, pos = TranslationEntry.from_bytes(blob, pos)
            decoded.append(entry)
        self.assertEqual(pos, len(blob))

        for expected, actual in zip(entries, decoded):
            self.assertEqual(actual.offset, expected.offset)
            self.assertEqual(actual.size, expected.size)
            self.assertEqual(actual.buffer, expected.buffer)

    def test_rejects_mismatched_or_truncated_entries(self):
        with self.assertRaises(ValueError):
            TranslationEntry(0x089D0000, 5, b"abc")
        with self.assertRaises(ValueError):
            TranslationEntry(0x089D0000, 1025, b"a" * 1025)

        truncated = struct.pack("<IH", 0x089D0000, 10) + b"short"
        with self.assertRaises(ValueError):
            TranslationEntry.from_bytes(truncated, 0)


if __name__ == "__main__":
    unittest.main()
