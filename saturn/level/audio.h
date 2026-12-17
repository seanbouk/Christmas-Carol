/* The level's sound on the SCSP, driven straight from the master SH-2 (the sound CPU is halted):
 * one-shot effects from the resident bank (sound RAM), and Scrooge's lines streamed into a looping
 * buffer. Data: tools/audio/build_sound.py (gen/sound.h, cd/SNDRES.DAT and cd/SOUND.DAT). */
#ifndef AUDIO_H
#define AUDIO_H

#include <stdbool.h>
#include <stdint.h>

#define AUDIO_PAN_MAX 15            /* pan: -15 (left) .. +15 (right), 3 dB a step on the far side */

void audio_hw_init(void);           /* from user_init, before any INTBACK: halts the sound CPU */
bool audio_load(void *lwram_base);  /* after LEVEL.DAT: the resident bank into sound RAM, then the lines */
void audio_vblank(void);            /* from the VBlank-IN handler */
uint32_t audio_vblanks(void);       /* vblanks since boot */
void audio_update(void);            /* once a frame: streams the line being spoken, starts delayed effects */

/* an effect from the resident bank: vol Q8 (256 = full), pan -15..15, pitch Q10 (1024 = as recorded),
 * delay in vblanks */
void audio_play(uint32_t smp, int32_t vol, int32_t pan, int32_t pitch, uint32_t delay);
/* the same, placed in the world: vol at 1 m, falling off with distance; panned by its bearing from
 * the camera (x, z its position; cx, cz the camera; s, c the sine and cosine of its yaw, Q14) */
void audio_play_at(uint32_t smp, int32_t vol, int32_t pitch, int32_t x, int32_t y, int32_t z,
                   int32_t cx, int32_t cy, int32_t cz, int32_t s, int32_t c);

/* the title's wind, looping: vol Q8 (0: off; changed while it plays: no restart) */
void audio_wind(int32_t vol);
void audio_wind_cut(uint32_t bark, uint32_t vblanks);   /* stop it that far into that line (the door's slam) */

void audio_bark(uint32_t bark);     /* speak a line (cuts off the one before) */
void audio_prefetch(uint32_t bark); /* read a line off the disc ahead of time, so it starts at once when asked for */
bool audio_bark_busy(void);         /* a line asked for and not yet over */
bool audio_bark_sounding(void);     /* ... and actually sounding (its start is in) */
int32_t audio_bark_at(void);        /* vblanks since the line began sounding (-1: none sounding) */

/* the ending's music box (the Coventry Carol), once, starting that many vblanks from now */
void audio_music(uint32_t delay);

#endif
