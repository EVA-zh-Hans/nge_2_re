#include <pspkernel.h>
#include <pspmodulemgr.h>

#include "character_status_overlay.h"
#include "loader_menu.h"
#include "runtime_args.h"
#include "runtime_patch.h"
#include "runtime_log.h"

#define DEFAULT_GAME_BASE 0x08804000u

PSP_MODULE_INFO("EVA2Runtime", PSP_MODULE_USER, 1, 0);

int module_start(SceSize args, void *argp)
{
    u32 game_base = DEFAULT_GAME_BASE;
    u32 flags = 0;

    RuntimeLog_Init();
    RuntimeLog_Printf("runtime module_start args=%u", (unsigned)args);

    if (args >= sizeof(SceUID) + sizeof(u32) && argp) {
        /* Legacy two-PRX startup: caller passes Eva2RuntimeStartArgs. */
        Eva2RuntimeStartArgs start_args;
        SceKernelModuleInfo info;

        start_args.boot_mid = -1;
        start_args.flags = 0;
        start_args.game_base = 0;
        if (args >= sizeof(start_args)) {
            start_args = *(const Eva2RuntimeStartArgs *)argp;
        } else {
            const u32 *raw = (const u32 *)argp;
            start_args.boot_mid = (SceUID)raw[0];
            start_args.flags = raw[1];
        }

        flags = start_args.flags;
        if (start_args.game_base != 0) {
            game_base = start_args.game_base;
        } else {
            if (start_args.boot_mid < 0) {
                RuntimeLog_Printf("runtime module_start: boot_mid < 0 and game_base == 0");
                return 0;
            }
            info.size = sizeof(info);
            if (sceKernelQueryModuleInfo(start_args.boot_mid, &info) < 0) {
                RuntimeLog_Printf(
                    "runtime module_start: sceKernelQueryModuleInfo failed for %d",
                    start_args.boot_mid);
                return 0;
            }
            game_base = info.segmentaddr[0];
        }
    } else {
        /*
         * Direct single-PRX startup from BOOT.BIN static trampoline:
         * argp carries the 4-byte game_base (0x08804000). Run the interactive
         * menu first, then apply all runtime patches without nested module loads.
         */
        if (args >= sizeof(u32) && argp) {
            u32 passed_base = *(const u32 *)argp;
            if (passed_base != 0) {
                game_base = passed_base;
            }
        }
        flags = Eva2Loader_RunMenu();
    }

    RuntimeLog_Printf("runtime game_base=%08x flags=%08x", (unsigned)game_base, (unsigned)flags);
    RuntimePatch_InstallAll(game_base, flags);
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
