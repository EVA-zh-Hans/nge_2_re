#include <pspkernel.h>
#include <pspmodulemgr.h>

#include "character_status_overlay.h"
#include "runtime_args.h"
#include "runtime_patch.h"
#include "runtime_log.h"

PSP_MODULE_INFO("EVA2Runtime", PSP_MODULE_USER, 1, 0);

int module_start(SceSize args, void *argp)
{
    Eva2RuntimeStartArgs start_args;
    SceKernelModuleInfo info;
    u32 game_base = 0;

    RuntimeLog_Init();
    RuntimeLog_Printf("runtime module_start args=%u", (unsigned)args);
    if (args < sizeof(SceUID) + sizeof(u32) || !argp) {
        RuntimeLog_Printf("runtime module_start: invalid args or argp");
        return 0;
    }

    start_args.boot_mid = -1;
    start_args.flags = 0;
    start_args.game_base = 0;
    if (args >= sizeof(start_args)) {
        start_args = *(Eva2RuntimeStartArgs *)argp;
    } else {
        const u32 *raw = (const u32 *)argp;
        start_args.boot_mid = (SceUID)raw[0];
        start_args.flags = raw[1];
    }

    RuntimeLog_Printf(
        "runtime start_args boot_mid=%d flags=%08x game_base=%08x",
        start_args.boot_mid,
        start_args.flags,
        (unsigned)start_args.game_base);

    if (start_args.game_base != 0) {
        game_base = start_args.game_base;
    } else {
        if (start_args.boot_mid < 0) {
            RuntimeLog_Printf("runtime module_start: boot_mid < 0 and game_base == 0");
            return 0;
        }

        info.size = sizeof(info);
        if (sceKernelQueryModuleInfo(start_args.boot_mid, &info) < 0) {
            RuntimeLog_Printf("runtime module_start: sceKernelQueryModuleInfo failed for %d", start_args.boot_mid);
            return 0;
        }
        game_base = info.segmentaddr[0];
    }

    RuntimeLog_Printf("runtime game_base=%08x", (unsigned)game_base);
    RuntimePatch_InstallAll(game_base, start_args.flags);
    CharacterStatusOverlay_Start(game_base);
    RuntimeLog_Printf("runtime install all done");
    return 0;
}

int module_stop(SceSize args, void *argp)
{
    (void)args;
    (void)argp;
    CharacterStatusOverlay_Stop();
    return 0;
}
