#pragma once

#include <psptypes.h>

/*
 * Display the interactive launcher option menu and splash image using direct
 * VRAM rendering (user-mode sceDisplay/sceCtrl/sceIo), then return the chosen
 * EVA2_FLAG_* bitmask.
 */
u32 Eva2Loader_RunMenu(void);
