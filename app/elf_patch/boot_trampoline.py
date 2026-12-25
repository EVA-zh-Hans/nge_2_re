"""Patch decrypted game BOOT.BIN with a pure user-mode static trampoline.

The trampoline runs in ``user_main`` immediately before ``main(argc, argv)``:
1. Preserves ``BOOT.BIN`` as the primary ``EBOOT.BIN`` at ``0x08804000`` (zero
   base-address shift, preserving CWCheat compatibility and full user-mode CFW
   compatibility).
2. Calls ``BOOT.BIN``'s own ``sceUmdActivate(1, "disc0:")`` and
   ``sceUmdWaitDriveStat(PSP_UMD_READABLE)`` so ``disc0:`` is mounted and ready
   on real PSP hardware (not only on PPSSPP).
3. Loads and starts a single user-mode PRX (``disc0:/PSP_GAME/SYSDIR/EVA2.PRX``)
   with ``game_base`` (4 bytes) passed via ``argp``, avoiding nested
   ``sceKernelLoadModule`` / ``sceKernelStartModule`` calls inside
   ``module_start``.
4. Restores ``argc``/``argv`` and tail-calls the original ``main(argc, argv)``.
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

# 32-byte zero-padded alignment gap between Segment 0 (0x1da9e0) and Segment 1 (0x1daa00).
SEG0_ORIG_SIZE = 0x001DA9E0
SEG0_EXTENDED_SIZE = 0x001DAA00
PATH_VADDR = SEG0_ORIG_SIZE
PATH_CAVE_SIZE = SEG0_EXTENDED_SIZE - SEG0_ORIG_SIZE
RUNTIME_PRX_PATH = b"disc0:/PSP_GAME/SYSDIR/EVA2.PRX\x00"

# Existing "disc0:\0" literal in BOOT.BIN .rodata.
DISC0_STR_VADDR = 0x001D81AC
EXPECTED_DISC0_STR = b"disc0:\x00"

FINI_DTOR_CALL_VADDR = 0x001AE794
EXPECTED_FINI_DTOR_CALL_INSN = 0x0C000000 | (0x00000040 >> 2)

STUB_BASE_HI = 0x001B0000
STUB_START_MODULE_VADDR = 0x001AE878
STUB_LOAD_MODULE_VADDR = 0x001AE880
STUB_UMD_WAIT_STAT_VADDR = 0x001AEC58
STUB_UMD_ACTIVATE_VADDR = 0x001AEC68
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


def _s1_offset(vaddr: int) -> int:
    delta = vaddr - STUB_BASE_HI
    if not (-0x8000 <= delta <= 0x7FFF):
        raise ValueError(f"Stub {vaddr:#x} out of signed 16-bit range from {STUB_BASE_HI:#x}")
    return delta & 0xFFFF


def build_trampoline_bytes(
    trampoline_vaddr: int = TRAMPOLINE_VADDR,
    path_vaddr: int = PATH_VADDR,
    disc0_vaddr: int = DISC0_STR_VADDR,
    umd_activate_stub: int = STUB_UMD_ACTIVATE_VADDR,
    umd_wait_stub: int = STUB_UMD_WAIT_STAT_VADDR,
    load_module_stub: int = STUB_LOAD_MODULE_VADDR,
    start_module_stub: int = STUB_START_MODULE_VADDR,
    original_main: int = ORIGINAL_MAIN_VADDR,
) -> bytes:
    """Assemble the 164-byte PIC MIPS trampoline."""
    disc0_hi, disc0_lo = _hi_lo_signed(disc0_vaddr)
    path_hi, path_lo = _hi_lo_signed(path_vaddr)

    # bgezal zero, +4 is at trampoline_vaddr + 0x0c; ra receives trampoline_vaddr + 0x14.
    pc_anchor = trampoline_vaddr + 0x14
    neg_anchor = (-pc_anchor) & 0xFFFF

    insns = [
        0x27BDFFE0,  # 0x24: addiu sp, sp, -32
        0xAFBF001C,  # 0x28: sw    ra, 28(sp)
        0xAFB10018,  # 0x2c: sw    s1, 24(sp)
        0x04110001,  # 0x30: bgezal zero, +4 (ra = game_base + 0x38)
        0xAFB00014,  # 0x34: sw    s0, 20(sp) (delay slot)
        0x27F00000 | neg_anchor,  # 0x38: addiu s0, ra, -0x38 (s0 = game_base)
        0x3C110000 | ((STUB_BASE_HI >> 16) & 0xFFFF),  # 0x3c: lui s1, 0x1b
        0x02308821,  # 0x40: addu  s1, s1, s0 (s1 = game_base + 0x1b0000)
        # 1) sceUmdActivate(1, game_base + disc0_vaddr)
        0x3C050000 | disc0_hi,  # 0x44: lui   a1, disc0_hi
        0x24A50000 | disc0_lo,  # 0x48: addiu a1, a1, disc0_lo
        0x00B02821,  # 0x4c: addu  a1, a1, s0
        0x26390000 | _s1_offset(umd_activate_stub),  # 0x50: addiu t9, s1, off
        0x0320F809,  # 0x54: jalr  t9
        0x24040001,  # 0x58: addiu a0, zero, 1 (delay slot)
        # 2) sceUmdWaitDriveStat(PSP_UMD_READABLE = 0x20)
        0x26390000 | _s1_offset(umd_wait_stub),  # 0x5c: addiu t9, s1, off
        0x0320F809,  # 0x60: jalr  t9
        0x24040020,  # 0x64: addiu a0, zero, 0x20 (delay slot)
        # 3) mid = sceKernelLoadModule(game_base + path_vaddr, 0, NULL)
        0x3C040000 | path_hi,  # 0x68: lui   a0, path_hi
        0x24840000 | path_lo,  # 0x6c: addiu a0, a0, path_lo
        0x00902021,  # 0x70: addu  a0, a0, s0
        0x26390000 | _s1_offset(load_module_stub),  # 0x74: addiu t9, s1, off
        0x00002821,  # 0x78: move  a1, zero
        0x0320F809,  # 0x7c: jalr  t9
        0x00003021,  # 0x80: move  a2, zero (delay slot)
        # 4) if (mid >= 0) sceKernelStartModule(mid, 4, &game_base, &status, NULL)
        0x04400008,  # 0x84: bltz  v0, 0xa8 (skip 8 insns after delay slot)
        0xAFB0000C,  # 0x88: sw    s0, 12(sp) (delay slot: argp[0] = game_base)
        0x26390000 | _s1_offset(start_module_stub),  # 0x8c: addiu t9, s1, off
        0x00402021,  # 0x90: move  a0, v0
        0x24050004,  # 0x94: addiu a1, zero, 4
        0x27A6000C,  # 0x98: addiu a2, sp, 12
        0x27A70008,  # 0x9c: addiu a3, sp, 8
        0x0320F809,  # 0xa0: jalr  t9
        0x00004021,  # 0xa4: move  t0, zero (delay slot: 5th arg option = NULL)
        # 5) Restore callee-saved regs and tail-call original main(argc=s4, argv=orig_sp)
        0x26190000 | (original_main & 0xFFFF),  # 0xa8: addiu t9, s0, original_main
        0x8FBF001C,  # 0xac: lw    ra, 28(sp)
        0x8FB10018,  # 0xb0: lw    s1, 24(sp)
        0x8FB00014,  # 0xb4: lw    s0, 20(sp)
        0x27BD0020,  # 0xb8: addiu sp, sp, 32
        0x03A02821,  # 0xbc: move  a1, sp
        0x03200008,  # 0xc0: jr    t9
        0x02802021,  # 0xc4: move  a0, s4 (delay slot)
    ]

    code = b"".join(struct.pack("<I", word) for word in insns)
    expected_len = TRAMPOLINE_END_VADDR - trampoline_vaddr
    if len(code) != expected_len:
        raise AssertionError(f"Trampoline code size {len(code)} != expected {expected_len}")
    return code


def _parse_prx_headers(
    data: bytes,
) -> tuple[int, int, int, int, dict[str, tuple[int, int, int]]]:
    if len(data) < 52 or data[:4] != ELF_MAGIC:
        raise ValueError("Input is not a valid decrypted ELF/PRX binary")

    e_phoff, e_shoff = struct.unpack_from("<II", data, 28)
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(
        "<HHHHH", data, 42
    )
    if e_phnum < 1 or e_shnum < 1 or e_shstrndx >= e_shnum:
        raise ValueError("Invalid ELF program/section header table")

    p_type, seg0_off, seg0_vaddr, _paddr, seg0_filesz, seg0_memsz = struct.unpack_from(
        "<6I", data, e_phoff
    )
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

    return e_phoff, seg0_off, seg0_filesz, seg0_memsz, sections


def patch_boot_bin_bytes(data: bytes) -> bytes:
    """Return a patched copy of decrypted BOOT.BIN with the runtime PRX trampoline."""
    e_phoff, seg0_off, seg0_filesz, seg0_memsz, sections = _parse_prx_headers(data)
    buf = bytearray(data)

    # 1. Verify expected instructions, stubs, "disc0:" literal, and trailing gap.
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

    for stub_vaddr in (
        STUB_START_MODULE_VADDR,
        STUB_LOAD_MODULE_VADDR,
        STUB_UMD_WAIT_STAT_VADDR,
        STUB_UMD_ACTIVATE_VADDR,
    ):
        words = struct.unpack_from("<II", buf, seg0_off + stub_vaddr)
        if words != EXPECTED_STUB_WORDS:
            raise ValueError(
                f"Unexpected stub at {stub_vaddr:#x}: {words!r} "
                f"(expected {EXPECTED_STUB_WORDS!r})"
            )

    disc0_off = seg0_off + DISC0_STR_VADDR
    if bytes(buf[disc0_off : disc0_off + len(EXPECTED_DISC0_STR)]) != EXPECTED_DISC0_STR:
        raise ValueError(f"Expected {EXPECTED_DISC0_STR!r} at {DISC0_STR_VADDR:#x}")

    if seg0_filesz != SEG0_ORIG_SIZE or seg0_memsz != SEG0_ORIG_SIZE:
        raise ValueError(
            f"Unexpected Segment 0 size: filesz={seg0_filesz:#x} memsz={seg0_memsz:#x} "
            f"(expected {SEG0_ORIG_SIZE:#x})"
        )

    path_off = seg0_off + PATH_VADDR
    if any(buf[path_off : path_off + PATH_CAVE_SIZE]):
        raise ValueError(f"Alignment gap at {PATH_VADDR:#x} is not zero-filled")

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

    # 4. Extend Segment 0 by 32 bytes into the existing alignment gap to hold
    #    the runtime PRX path string, write the PIC trampoline, and redirect 0x2cc.
    if len(RUNTIME_PRX_PATH) > PATH_CAVE_SIZE:
        raise ValueError("RUNTIME_PRX_PATH exceeds 32-byte gap")
    struct.pack_into("<II", buf, e_phoff + 16, SEG0_EXTENDED_SIZE, SEG0_EXTENDED_SIZE)
    buf[path_off : path_off + PATH_CAVE_SIZE] = RUNTIME_PRX_PATH.ljust(
        PATH_CAVE_SIZE, b"\x00"
    )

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
        description="Patch decrypted BOOT.BIN with the EVA2.PRX static trampoline."
    )
    parser.add_argument("-i", "--input", required=True, type=Path, help="Decrypted BOOT.BIN")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Patched EBOOT.BIN")
    args = parser.parse_args()
    patch_boot_bin_file(args.input, args.output)
    print(f"Patched EBOOT trampoline: {args.input} -> {args.output}")


if __name__ == "__main__":
    main()
