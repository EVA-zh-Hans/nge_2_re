#include <string.h>
#include <pspkernel.h>
#include <pspiofilemgr.h>
#include <pspsysmem.h>
#include <psptypes.h>

#include "hook_write.h"
#include "runtime_log.h"

#define EBTRANS_HEADER_SIZE 4u
#define EBTRANS_ENTRY_HEADER_SIZE 6u
#define EBTRANS_MAX_FILE_SIZE (2u * 1024u * 1024u)

static u16 read_u16_le(const u8 *p)
{
    return (u16)((u16)p[0] | ((u16)p[1] << 8));
}

static u32 read_u32_le(const u8 *p)
{
    return (u32)p[0]
        | ((u32)p[1] << 8)
        | ((u32)p[2] << 16)
        | ((u32)p[3] << 24);
}

static int read_exact(SceUID fd, u8 *dst, u32 total_bytes)
{
    u32 offset = 0;
    while (offset < total_bytes) {
        int n = sceIoRead(fd, dst + offset, total_bytes - offset);
        if (n <= 0) {
            return (n < 0) ? n : -1;
        }
        offset += (u32)n;
    }
    return 0;
}

int ExternalTranslationPatch_Apply(u32 game_base, const char *filename)
{
    u32 start_us = sceKernelGetSystemTimeLow();
    SceUID fd = sceIoOpen(filename, PSP_O_RDONLY, 0777);
    if (fd < 0) {
        RuntimeLog_Printf("ebtrans open failed: %08x", (unsigned)fd);
        return fd;
    }

    SceOff raw_size = sceIoLseek(fd, 0, PSP_SEEK_END);
    if (raw_size < (SceOff)EBTRANS_HEADER_SIZE || raw_size > (SceOff)EBTRANS_MAX_FILE_SIZE) {
        sceIoClose(fd);
        RuntimeLog_Printf("ebtrans invalid size: %d", (int)raw_size);
        return -1;
    }
    if (sceIoLseek(fd, 0, PSP_SEEK_SET) < 0) {
        sceIoClose(fd);
        return -1;
    }

    u32 file_size = (u32)raw_size;
    SceUID memid = sceKernelAllocPartitionMemory(
        PSP_MEMORY_PARTITION_USER,
        "EVA2_EBTRANS",
        PSP_SMEM_High,
        file_size,
        NULL);
    if (memid < 0) {
        sceIoClose(fd);
        RuntimeLog_Printf("ebtrans alloc failed: %08x (%u bytes)", (unsigned)memid, (unsigned)file_size);
        return memid;
    }

    u8 *buf = (u8 *)sceKernelGetBlockHeadAddr(memid);
    int read_err = read_exact(fd, buf, file_size);
    sceIoClose(fd);
    if (read_err < 0) {
        sceKernelFreePartitionMemory(memid);
        RuntimeLog_Printf("ebtrans read failed: %d", read_err);
        return read_err;
    }

    u32 count = read_u32_le(buf);
    u32 pos = EBTRANS_HEADER_SIZE;
    u32 applied = 0;

    for (u32 i = 0; i < count; ++i) {
        if (pos + EBTRANS_ENTRY_HEADER_SIZE > file_size) {
            break;
        }
        u32 ram_offset = read_u32_le(buf + pos);
        u16 payload_size = read_u16_le(buf + pos + 4);
        pos += EBTRANS_ENTRY_HEADER_SIZE;

        if (pos + (u32)payload_size > file_size) {
            break;
        }

        if (payload_size > 0) {
            HookWrite_Copy(
                HookWrite_GameAddr(game_base, ram_offset),
                buf + pos,
                payload_size);
        }
        pos += (u32)payload_size;
        ++applied;
    }

    sceKernelFreePartitionMemory(memid);

    u32 elapsed_us = sceKernelGetSystemTimeLow() - start_us;
    RuntimeLog_Printf(
        "ebtrans applied %u/%u entries (%u bytes) in %u us",
        (unsigned)applied,
        (unsigned)count,
        (unsigned)file_size,
        (unsigned)elapsed_us);

    return (applied == count) ? 0 : -1;
}
