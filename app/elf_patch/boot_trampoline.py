"""Patch decrypted game BOOT.BIN with a pure user-mode static trampoline.

The trampoline runs in ``user_main`` immediately before ``main(argc, argv)``:
1. Preserves ``BOOT.BIN`` as the primary ``EBOOT.BIN`` at ``0x08804000`` (zero
   base-address shift, preserving CWCheat compatibility and full user-mode CFW
   compatibility).
2. Calls ``BOOT.BIN``'s own user-mode ``sceKernelLoadModule`` and
   ``sceKernelStartModule`` stubs to run ``disc0:/PSP_GAME/SYSDIR/EVA2LOAD.PRX``
   with ``game_base`` (4 bytes) passed via ``argp``.
3. Restores ``argc``/``argv`` and tail-calls the original ``main(argc, argv)``.
"""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

ELF_MAGIC = b"\x7fELF"
SHT_PRXRELOC = 0x700000A0
R_MIPS_NONE = 0
R_MIPS_26 = 4

# Known ULJS00064 / ULJS00061 decrypted BOOT.BIN layout constants.
MAIN_CALL_VADDR = 0x000002CC
ORIGINAL_MAIN_VADDR = 0x000007D8
EXPECTED_MAIN_CALL_INSN = 0x0C000000 | (ORIGINAL_MAIN_VADDR >> 2)

TRAMPOLINE_VADDR = 0x00000024
TRAMPOLINE_END_VADDR = 0x000000C8  # 164 bytes: 0x24..0x40 pad + 0x40..0xc8 dtor
PATH_VADDR = 0x000000A4
LOADER_PRX_PATH = b"disc0:/PSP_GAME/SYSDIR/EVA2LOAD.PRX\x00"

FINI_DTOR_CALL_VADDR = 0x001AE794
EXPECTED_FINI_DTOR_CALL_INSN = 0x0C000000 | (0x00000040 >> 2)

STUB_START_MODULE_VADDR = 0x001AE878
STUB_LOAD_MODULE_VADDR = 0x001AE880
EXPECTED_STUB_WORDS = (0x03E00008, 0x00000000)  # jr ra; nop


def _hi_lo_signed(value: int) -> tuple[int, int]:
    """Split a 32-bit offset into (lui_imm, signed_addiu_imm16)."""
    lo = value & 0xFFFF
    if lo >= 0x8000:
        hi = ((value >> 16) + 1) & 0xFFFF
        lo_signed = lo - 0x10000
    else:
        hi = (value >> 16) & 0xFFFF
        lo_signed = lo
    return hi, lo_signed & 0xFFFF


def build_trampoline_bytes(
    loader_path: bytes = LOADER_PRX_PATH,
    trampoline_vaddr: int = TRAMPOLINE_VADDR,
    path_vaddr: int = PATH_VADDR,
    load_module_stub: int = STUB_LOAD_MODULE_VADDR,
    start_module_stub: int = STUB_START_MODULE_VADDR,
    original_main: int = ORIGINAL_MAIN_VADDR,
) -> bytes:
    """Assemble the 164-byte PIC MIPS trampoline + NUL-terminated PRX path."""
    if not loader_path.endswith(b"\x00"):
        loader_path = loader_path + b"\x00"

    code_budget = path_vaddr - trampoline_vaddr
    path_budget = TRAMPOLINE_END_VADDR - path_vaddr
    if len(loader_path) > path_budget:
        raise ValueError(
            f"Loader path ({len(loader_path)} bytes) exceeds {path_budget}-byte cave"
        )

    load_hi, load_lo = _hi_lo_signed(load_module_stub)
    start_hi, start_lo = _hi_lo_signed(start_module_stub)

    # bgezal zero, +4 is at trampoline_vaddr + 0x10; ra receives trampoline_vaddr + 0x18.
    pc_anchor = trampoline_vaddr + 0x18
    neg_anchor = (-pc_anchor) & 0xFFFF

    insns = [
        0x27BDFFE0,  # 0x24: addiu sp, sp, -32
        0xAFBF001C,  # 0x28: sw    ra, 28(sp)
        0xAFA40018,  # 0x2c: sw    a0, 24(sp)
        0xAFA50014,  # 0x30: sw    a1, 20(sp)
        0x04110001,  # 0x34: bgezal zero, +4 (ra = game_base + 0x3c)
        0xAFB00010,  # 0x38: sw    s0, 16(sp) (delay slot)
        0x27F00000 | neg_anchor,  # 0x3c: addiu s0, ra, -0x3c (s0 = game_base)
        # mid = sceKernelLoadModule(game_base + path_vaddr, 0, NULL)
        0x3C190000 | load_hi,  # 0x40: lui   t9, load_hi
        0x27390000 | load_lo,  # 0x44: addiu t9, t9, load_lo
        0x0330C821,  # 0x48: addu  t9, t9, s0
        0x26040000 | (path_vaddr & 0xFFFF),  # 0x4c: addiu a0, s0, path_vaddr
        0x00002821,  # 0x50: move  a1, zero
        0x0320F809,  # 0x54: jalr  t9
        0x00003021,  # 0x58: move  a2, zero (delay slot)
        # if (mid >= 0) sceKernelStartModule(mid, 4, &game_base, &status, NULL)
        0x0440000A,  # 0x5c: bltz  v0, 0x88 (skip 10 insns after delay slot)
        0xAFB0000C,  # 0x60: sw    s0, 12(sp) (delay slot: argp[0] = game_base)
        0x3C190000 | start_hi,  # 0x64: lui   t9, start_hi
        0x27390000 | start_lo,  # 0x68: addiu t9, t9, start_lo
        0x0330C821,  # 0x6c: addu  t9, t9, s0
        0x00402021,  # 0x70: move  a0, v0
        0x24050004,  # 0x74: addiu a1, zero, 4
        0x27A6000C,  # 0x78: addiu a2, sp, 12
        0x27A70008,  # 0x7c: addiu a3, sp, 8
        0x0320F809,  # 0x80: jalr  t9
        0x00004021,  # 0x84: move  t0, zero (delay slot: 5th arg option = NULL)
        # Restore regs and tail-call original main(argc, argv)
        0x26190000 | (original_main & 0xFFFF),  # 0x88: addiu t9, s0, original_main
        0x8FBF001C,  # 0x8c: lw    ra, 28(sp)
        0x8FA40018,  # 0x90: lw    a0, 24(sp)
        0x8FA50014,  # 0x94: lw    a1, 20(sp)
        0x8FB00010,  # 0x98: lw    s0, 16(sp)
        0x03200008,  # 0x9c: jr    t9
        0x27BD0020,  # 0xa0: addiu sp, sp, 32 (delay slot)
    ]

    code = b"".join(struct.pack("<I", word) for word in insns)
    if len(code) != code_budget:
        raise AssertionError(
            f"Trampoline code size {len(code)} != expected {code_budget}"
        )

    padded_path = loader_path.ljust(path_budget, b"\x00")
    return code + padded_path


def _parse_prx_sections(data: bytes) -> tuple[int, dict[str, tuple[int, int, int]]]:
    if len(data) < 52 or data[:4] != ELF_MAGIC:
        raise ValueError("Input is not a valid decrypted ELF/PRX binary")

    e_phoff, e_shoff = struct.unpack_from("<II", data, 28)
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(
        "<HHHHH", data, 42
    )
    if e_phnum < 1 or e_shnum < 1 or e_shstrndx >= e_shnum:
        raise ValueError("Invalid ELF program/section header table")

    # Segment 0 carries .init/.text/.fini/.sceStub.text at vaddr 0x0.
    p_type, seg0_off, seg0_vaddr = struct.unpack_from("<III", data, e_phoff)
    if p_type != 1 or seg0_vaddr != 0:
        raise ValueError(
            f"Unexpected Segment 0 header: type={p_type}, vaddr={seg0_vaddr:#x}"
        )

    shstr_off = struct.unpack_from(
        "<I", data, e_shoff + e_shstrndx * e_shentsize + 16
    )[0]
    sections: dict[str, tuple[int, int, int]] = {}
    for idx in range(e_shnum):
        sh_name, sh_type, _flags, _addr, sh_off, sh_size = struct.unpack_from(
            "<6I", data, e_shoff + idx * e_shentsize
        )
        name_end = data.index(b"\x00", shstr_off + sh_name)
        name = data[shstr_off + sh_name : name_end].decode("ascii", errors="ignore")
        sections[name] = (sh_type, sh_off, sh_size)

    return seg0_off, sections


def patch_boot_bin_bytes(data: bytes) -> bytes:
    """Return a patched copy of decrypted BOOT.BIN with the loader trampoline."""
    seg0_off, sections = _parse_prx_sections(data)
    buf = bytearray(data)

    # 1. Verify expected instructions at patch sites and stubs.
    main_call_off = seg0_off + MAIN_CALL_VADDR
    (main_call_word,) = struct.unpack_from("<I", buf, main_call_off)
    if main_call_word != EXPECTED_MAIN_CALL_INSN:
        raise ValueError(
            f"Unexpected instruction at {MAIN_CALL_VADDR:#x}: "
            f"{main_call_word:#010x} (expected {EXPECTED_MAIN_CALL_INSN:#010x})"
        )

    fini_call_off = seg0_off + FINI_DTOR_CALL_VADDR
    (fini_call_word,) = struct.unpack_from("<I", buf, fini_call_off)
    if fini_call_word != EXPECTED_FINI_DTOR_CALL_INSN:
        raise ValueError(
            f"Unexpected instruction at {FINI_DTOR_CALL_VADDR:#x}: "
            f"{fini_call_word:#010x} (expected {EXPECTED_FINI_DTOR_CALL_INSN:#010x})"
        )

    for stub_vaddr in (STUB_START_MODULE_VADDR, STUB_LOAD_MODULE_VADDR):
        words = struct.unpack_from("<II", buf, seg0_off + stub_vaddr)
        if words != EXPECTED_STUB_WORDS:
            raise ValueError(
                f"Unexpected stub at {stub_vaddr:#x}: {words!r} "
                f"(expected {EXPECTED_STUB_WORDS!r})"
            )

    # 2. Neutralize .rel.text relocations inside the trampoline cave (0x24..0xc8)
    #    and verify that 0x2cc keeps its existing R_MIPS_26 relocation.
    rel_text = sections.get(".rel.text")
    if rel_text is None or rel_text[0] != SHT_PRXRELOC:
        raise ValueError("Missing SHT_PRXRELOC .rel.text section")
    _, rel_text_off, rel_text_size = rel_text

    saw_main_call_reloc = False
    for entry_off in range(rel_text_off, rel_text_off + rel_text_size, 8):
        r_offset, r_info = struct.unpack_from("<II", buf, entry_off)
        rtype = r_info & 0xFF
        if TRAMPOLINE_VADDR <= r_offset < TRAMPOLINE_END_VADDR:
            struct.pack_into("<I", buf, entry_off + 4, (r_info & ~0xFF) | R_MIPS_NONE)
        elif r_offset == MAIN_CALL_VADDR and rtype == R_MIPS_26:
            saw_main_call_reloc = True

    if not saw_main_call_reloc:
        raise ValueError(f"Missing R_MIPS_26 relocation at {MAIN_CALL_VADDR:#x}")

    # 3. Neutralize .fini's call to __do_global_dtors_aux (0x40) and its reloc.
    rel_fini = sections.get(".rel.fini")
    if rel_fini is not None and rel_fini[0] == SHT_PRXRELOC:
        _, rel_fini_off, rel_fini_size = rel_fini
        for entry_off in range(rel_fini_off, rel_fini_off + rel_fini_size, 8):
            r_offset, r_info = struct.unpack_from("<II", buf, entry_off)
            if r_offset == FINI_DTOR_CALL_VADDR:
                struct.pack_into(
                    "<I", buf, entry_off + 4, (r_info & ~0xFF) | R_MIPS_NONE
                )
    struct.pack_into("<I", buf, fini_call_off, 0x00000000)  # nop

    # 4. Write the PIC trampoline + path into 0x24..0xc8 and redirect 0x2cc.
    trampoline = build_trampoline_bytes()
    cave_off = seg0_off + TRAMPOLINE_VADDR
    buf[cave_off : cave_off + len(trampoline)] = trampoline
    patched_jal = 0x0C000000 | (TRAMPOLINE_VADDR >> 2)
    struct.pack_into("<I", buf, main_call_off, patched_jal)

    return bytes(buf)


def patch_boot_bin_file(input_path: Path, output_path: Path) -> None:
    raw = input_path.read_bytes()
    patched = patch_boot_bin_bytes(raw)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(patched)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Patch decrypted BOOT.BIN with the EVA2LOAD.PRX static trampoline."
    )
    parser.add_argument("-i", "--input", required=True, type=Path, help="Decrypted BOOT.BIN")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Patched EBOOT.BIN")
    args = parser.parse_args()
    patch_boot_bin_file(args.input, args.output)
    print(f"Patched EBOOT trampoline: {args.input} -> {args.output}")


if __name__ == "__main__":
    main()
