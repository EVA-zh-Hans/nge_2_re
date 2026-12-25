import struct
import unittest
from pathlib import Path

from app.elf_patch.boot_trampoline import (
    DISC0_STR_VADDR,
    EXPECTED_DISC0_STR,
    EXPECTED_FINI_DTOR_CALL_INSN,
    EXPECTED_MAIN_CALL_INSN,
    FINI_DTOR_CALL_VADDR,
    MAIN_CALL_VADDR,
    PATH_VADDR,
    R_MIPS_26,
    R_MIPS_NONE,
    RUNTIME_PRX_PATH,
    SEG0_EXTENDED_SIZE,
    SEG0_ORIG_SIZE,
    SHT_PRXRELOC,
    STUB_LOAD_MODULE_VADDR,
    STUB_START_MODULE_VADDR,
    STUB_UMD_ACTIVATE_VADDR,
    STUB_UMD_WAIT_STAT_VADDR,
    TRAMPOLINE_END_VADDR,
    TRAMPOLINE_VADDR,
    build_trampoline_bytes,
    patch_boot_bin_bytes,
)


def _make_synthetic_boot_bin() -> bytes:
    """Build a minimal valid PSP PRX ELF matching BOOT.BIN's patch sites."""
    seg0_off = 0x80
    seg0_file_span = SEG0_EXTENDED_SIZE  # Includes the 32-byte zero gap before PH[1]
    shstrtab = b"\x00.rel.text\x00.rel.fini\x00.shstrtab\x00"
    rel_text_entries = [
        (0x48, (1 << 16) | 5),
        (0xA4, 4),
        (MAIN_CALL_VADDR, R_MIPS_26),
    ]
    rel_fini_entries = [
        (FINI_DTOR_CALL_VADDR, R_MIPS_26),
    ]

    rel_text_off = seg0_off + seg0_file_span
    rel_text_bytes = b"".join(struct.pack("<II", o, i) for o, i in rel_text_entries)
    rel_fini_off = rel_text_off + len(rel_text_bytes)
    rel_fini_bytes = b"".join(struct.pack("<II", o, i) for o, i in rel_fini_entries)
    shstr_off = rel_fini_off + len(rel_fini_bytes)
    shoff = shstr_off + len(shstrtab)

    buf = bytearray(shoff + 4 * 40)
    # ELF header
    buf[0:4] = b"\x7fELF"
    struct.pack_into("<II", buf, 28, 0x34, shoff)
    struct.pack_into("<HHHHH", buf, 42, 32, 1, 40, 4, 3)
    # PH[0] with original size 0x1da9e0 (32-byte zero gap follows before relocs)
    struct.pack_into(
        "<8I", buf, 0x34, 1, seg0_off, 0, 0, SEG0_ORIG_SIZE, SEG0_ORIG_SIZE, 7, 0x40
    )

    # Expected instructions, stubs, and "disc0:\0" literal
    struct.pack_into("<I", buf, seg0_off + MAIN_CALL_VADDR, EXPECTED_MAIN_CALL_INSN)
    struct.pack_into(
        "<I", buf, seg0_off + FINI_DTOR_CALL_VADDR, EXPECTED_FINI_DTOR_CALL_INSN
    )
    for stub in (
        STUB_START_MODULE_VADDR,
        STUB_LOAD_MODULE_VADDR,
        STUB_UMD_WAIT_STAT_VADDR,
        STUB_UMD_ACTIVATE_VADDR,
    ):
        struct.pack_into("<II", buf, seg0_off + stub, 0x03E00008, 0x00000000)

    disc0_off = seg0_off + DISC0_STR_VADDR
    buf[disc0_off : disc0_off + len(EXPECTED_DISC0_STR)] = EXPECTED_DISC0_STR

    # Relocations + shstrtab
    buf[rel_text_off : rel_text_off + len(rel_text_bytes)] = rel_text_bytes
    buf[rel_fini_off : rel_fini_off + len(rel_fini_bytes)] = rel_fini_bytes
    buf[shstr_off : shstr_off + len(shstrtab)] = shstrtab

    # Section headers: [0] NULL, [1] .rel.text, [2] .rel.fini, [3] .shstrtab
    struct.pack_into(
        "<6I",
        buf,
        shoff + 1 * 40,
        1,
        SHT_PRXRELOC,
        0,
        0,
        rel_text_off,
        len(rel_text_bytes),
    )
    struct.pack_into(
        "<6I",
        buf,
        shoff + 2 * 40,
        11,
        SHT_PRXRELOC,
        0,
        0,
        rel_fini_off,
        len(rel_fini_bytes),
    )
    struct.pack_into(
        "<6I", buf, shoff + 3 * 40, 21, 3, 0, 0, shstr_off, len(shstrtab)
    )
    return bytes(buf)


class BootTrampolineTests(unittest.TestCase):
    def test_build_trampoline_size(self):
        blob = build_trampoline_bytes()
        self.assertEqual(len(blob), TRAMPOLINE_END_VADDR - TRAMPOLINE_VADDR)

    def test_patch_synthetic_boot_bin(self):
        raw = _make_synthetic_boot_bin()
        patched = patch_boot_bin_bytes(raw)
        self.assertEqual(len(patched), len(raw))

        # Segment 0 extended by 32 bytes into alignment gap for path string
        filesz, memsz = struct.unpack_from("<II", patched, 0x34 + 16)
        self.assertEqual(filesz, SEG0_EXTENDED_SIZE)
        self.assertEqual(memsz, SEG0_EXTENDED_SIZE)
        self.assertEqual(
            patched[0x80 + PATH_VADDR : 0x80 + PATH_VADDR + len(RUNTIME_PRX_PATH)],
            RUNTIME_PRX_PATH,
        )

        # 0x2cc redirected to jal 0x24
        (jal_word,) = struct.unpack_from("<I", patched, 0x80 + MAIN_CALL_VADDR)
        self.assertEqual(jal_word, 0x0C000000 | (TRAMPOLINE_VADDR >> 2))

        # .fini call neutralized to nop
        (fini_word,) = struct.unpack_from("<I", patched, 0x80 + FINI_DTOR_CALL_VADDR)
        self.assertEqual(fini_word, 0x00000000)

        # Relocations inside cave zeroed to R_MIPS_NONE; 0x2cc preserved
        rel_off = 0x80 + SEG0_EXTENDED_SIZE
        _, info0 = struct.unpack_from("<II", patched, rel_off)
        _, info1 = struct.unpack_from("<II", patched, rel_off + 8)
        _, info2 = struct.unpack_from("<II", patched, rel_off + 16)
        self.assertEqual(info0 & 0xFF, R_MIPS_NONE)
        self.assertEqual(info1 & 0xFF, R_MIPS_NONE)
        self.assertEqual(info2 & 0xFF, R_MIPS_26)

    def test_rejects_already_patched_or_invalid(self):
        patched = patch_boot_bin_bytes(_make_synthetic_boot_bin())
        with self.assertRaises(ValueError):
            patch_boot_bin_bytes(patched)
        with self.assertRaises(ValueError):
            patch_boot_bin_bytes(b"NOT_AN_ELF")

    def test_real_boot_bin_if_present(self):
        boot = Path("build/ULJS00064/PSP_GAME/SYSDIR/BOOT.BIN")
        if not boot.is_file():
            self.skipTest("Decrypted BOOT.BIN fixture not present")
        patched = patch_boot_bin_bytes(boot.read_bytes())
        self.assertEqual(len(patched), boot.stat().st_size)


if __name__ == "__main__":
    unittest.main()
