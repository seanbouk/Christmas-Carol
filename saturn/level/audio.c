/* The level's sound: see audio.h.
 *
 * Sound RAM (512 KiB, the SCSP's):
 *   0x00000-0x1FFFF  the voice ring: 65536 16-bit samples at 11025 Hz (5.9 s), played by slot 0 on
 *                    a loop; the line is decoded from IMA ADPCM a little ahead of where it's playing
 *   (low work RAM, from SND_LWRAM_OFF: two buffers, each a line read off the disc: the one being
 *   spoken and one read ahead (audio_prefetch: the game asks for a Look's line when its prompt shows,
 *   the scene its next line), so most start at once. Otherwise a line's read when it's asked for and
 *   plays once its first sectors are in, ~0.25 s later (the drive gives ~27 times what a line needs).
 *   A sector's read every 45 s the disc's not been used, so the drive never spins down.)
 *   0x20000-         the resident bank: signed 8-bit samples at 22050 Hz (footsteps, creaks), then
 *                    the title's wind (a loop, played by WIND_SLOT), then the music box's tines
 *   0x7C000-0x7FFFF  the effects DSP's ring: the music box's reverb (tools/audio/carol.py)
 * Slots 1..AUDIO_SLOTS-1 play effects, round robin, the oldest taken when all are busy; the music box
 * plays on MUS_SLOT0..30, its notes started from the vblank interrupt (to the frame, whatever the
 * game's rate), never while the main loop is part way through setting a slot (_busy). */
#include <yaul.h>

#include <string.h>

#include <cd-block/cmd.h>

#include "audio.h"
#include "disc.h"
#include "sound.h"                  /* tools/audio/build_sound.py */

#define SRAM(o) ((volatile uint8_t *)(0x25A00000UL + (o)))
#define VOICE_SLOT 0
#define VOICE_RING 65536u           /* samples */
#define VOICE_AHEAD 6144u           /* decoded this far ahead of the play position (~0.56 s) */
#define VOICE_START 3072u           /* decoded before the line starts */
#define SECTOR 2048u
#define SECTOR_SMP (SECTOR * 2u)    /* samples in a sector of ADPCM */
#define LEAD_SECTORS 4u             /* read before the line starts (1.5 s) */
#define SECTORS_A_FRAME 4u          /* most moved out of the CD block a frame (the drive gives ~2.5) */
#define AUDIO_SLOTS 18
#define MUS_SLOT0 18                /* the music box: 18..30 */
#define MUS_SLOTS 13
#define WIND_SLOT 31                /* the title's wind (effects use 1..AUDIO_SLOTS-1) */
#define MUS_IMXL 7                  /* the music's send to the reverb (full) */
#ifndef MUS_EFSDL
#define MUS_EFSDL 7                 /* the reverb's return (full): EFREG 14 left, 15 right, through slots 14, 15 */
#endif
#define MUS_TAIL 360                /* after the last note, this long (vblanks) before the box's last chord is let go */
#define MUS_FADE_RR 8               /* ... over a couple of seconds */
#define MUS_RR 14                   /* a ringing note cut off for a new one: let go over ~0.1 s */
#define DELAYED_MAX 8
/* DIPAN's side bit: set, the level falls on the left (the sound moves right). Checked against
 * Mednafen's output (saturn/level: TEST_SND) */
#define PAN_SIDE_RIGHT 0x10

static volatile uint32_t _vb;       /* vblanks since boot */
static volatile bool _busy;         /* the main loop is setting a slot: the interrupt leaves the SCSP alone */
static uint8_t _dp[32];             /* each slot's DIPAN, as last set */
static uint8_t _ef[32];             /* each slot's EFSDL << 5 | EFPAN (the DSP's outputs come out through slots 0..15) */
static volatile int32_t _mus_t0 = -1;   /* the music box: vblank it starts (-1: not yet, -2: played) */
static volatile uint32_t _mus_i;    /* its next note */
static uint32_t _mus_on;            /* its slots keyed on */
static uint32_t _mus_next;
static uint8_t *_lw;                /* low work RAM from SND_LWRAM_OFF: two line buffers, then a sector */
static uint32_t _dat_fad;           /* SOUND.DAT on the disc */

static uint32_t _slot_end[AUDIO_SLOTS];   /* vblank each effect slot is free again */
static uint32_t _slot_on;                  /* effect slots keyed on (bit per slot) */
static uint32_t _slot_next = 1;

typedef struct { uint32_t at, smp; int16_t vol, pan, pitch; } delayed_t;
static delayed_t _delayed[DELAYED_MAX];
static uint32_t _ndelayed;

/* Two buffers, each holding a line read off the disc (or being read): the one being spoken, and
 * one read ahead (audio_prefetch), so a line asked for can start at once. */
#define VBUF_BYTES SND_VBUF_BYTES   /* each (gen/sound.h: the longest line fits) */
typedef struct { int32_t bark; uint32_t got, nsec, used; } vbuf_t;   /* sectors in, of; last asked for */
static vbuf_t _vb_[2] = { { -1, 0, 0, 0 }, { -1, 0, 0, 0 } };
static uint32_t _use_n;
/* the line being spoken: from buffer _pb */
static bool _v_on;
static int32_t _pb = -1;
static bool _v_live;                /* a line is being spoken (or about to be, its start coming in) */
static uint32_t _v_n, _v_wr, _v_t0, _v_rate;   /* its samples; decoded so far; the vblank it started; Hz */
static int32_t _v_pred, _v_idx;
/* the disc: the read under way (into buffer _cd_buf, 2: the keep-alive sector; sectors still to
 * come), and what's waiting for it: a line to speak, one to read ahead. One read at a time, each
 * to its end, so no sector of one lands in another. */
static int32_t _cd_buf = -1;
static uint32_t _cd_left, _cd_idle;
static int32_t _want_play = -1, _want_pre = -1;
#define KEEPALIVE_VB (45u * 60u)    /* a sector read after this long without one: the drive keeps spinning */

/* the wind: on, and the line whose moment (so many vblanks in) cuts it */
static bool _wind_on;
static int32_t _wind_vol;           /* as last set (Q8) */
#ifndef WIND_DIP_VB
#define WIND_DIP_VB 24              /* the door nearly shut: the wind sinks over this long before the cut */
#endif
#ifndef WIND_DIP_TO
#define WIND_DIP_TO 100             /* ... to this much of itself (Q8: ~40%) */
#endif
static int32_t _wind_cut_bark = -1;
static uint32_t _wind_cut_vb;

static const int16_t _ima_step[89] = {
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88,
    97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658,
    724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660,
    4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818,
    18500, 20350, 22385, 24623, 27086, 29794, 32767 };
static const int8_t _ima_idx[8] = { -1, -1, -1, -1, 2, 4, 6, 8 };

void
audio_hw_init(void)
{
    scsp_init();
    /* every slot off and cleared (the BIOS left its own settings: a slot's EFSDL also mixes in a
     * DSP output) */
    for (uint8_t s = 0; s < SCSP_SLOT_COUNT; s++) {
        for (uint8_t w = 0; w < SCSP_SLOT_WORD_COUNT; w++) scsp_slot_word_set(s, w, 0);
    }
    scsp_slot_kyonex_execute();
    /* Stop the effects DSP. Halting the sound CPU leaves it running the BIOS's program (the boot
     * jingle's reverb), which went on writing its echo ring over sound RAM 0x30000-0x3FFFF: the
     * board and stair samples stored there came out as a held level and a high whine. An empty
     * program writes nothing; the ring goes to the top of sound RAM (16 KiB, kept free). */
    volatile uint16_t * const dsp = (volatile uint16_t *)0x25B00700UL;   /* COEF, MADRS, then MPRO */
    for (uint32_t i = 0; i < (0x0C00 - 0x0700) / 2; i++) dsp[i] = 0;
    /* then the music box's reverb (it hears only MIXS 0, which only the music's slots send to, and
     * its outputs are heard only once the music starts) */
    scsp_rbl_rbp_set(scsp_rbl_rbp_pack(0, 0x7C000));
    for (uint32_t i = 0; i < 64; i++) dsp[i] = carol_coef[i];
    for (uint32_t i = 0; i < 32; i++) dsp[0x40 + i] = carol_madrs[i];
    for (uint32_t i = 0; i < CAROL_MPRO_N; i++) dsp[0x80 + i] = carol_mpro[i];
    scsp_mvol_set(scsp_mvol_pack(true, false, 15));
}

static void _mus_tick(void);

void
audio_vblank(void)
{
    _vb++;
    if (_mus_t0 >= 0 && !_busy) _mus_tick();         /* (_vb - _mus_t0 may be "negative": the delay) */
}

uint32_t
audio_vblanks(void)
{
    return _vb;
}

/* The CD block's data, a sector at a time through its 32-bit window (0x25818000), as Sega's own
 * libraries take it. libyaul reads its 16-bit data register instead, which Yabause (the emulator in
 * browsers, with its stand-in for the BIOS) answers with zeros: the file system read as nothing
 * (2026-12-17). */
#define CD_HIRQ ((volatile uint16_t *)0x25890008UL)
#define CD_HIRQ_DRDY 0x0002
#define CD_DATA ((volatile uint32_t *)0x25818000UL)

bool
disc_transfer(void *dst, uint32_t nsec)
{
    if (cd_block_cmd_sector_data_get_delete(0, 0, (uint16_t)nsec) != 0) return false;
    uint32_t tries = 0;
    while (!(*CD_HIRQ & CD_HIRQ_DRDY)) if (++tries > 2000000u) return false;
    uint32_t *d = (uint32_t *)dst;
    for (uint32_t i = 0; i < nsec * (2048u / 4u); i++) d[i] = *CD_DATA;
    return cd_block_cmd_data_transfer_end() == 0;
}

bool
disc_read(uint32_t fad, void *dst, uint32_t bytes)
{
    uint32_t left = (bytes + 2047u) / 2048u;
    if (cd_block_cmd_selector_reset(0, 0) != 0) return false;
    if (cd_block_cmd_cd_dev_connection_set(0) != 0) return false;
    if (cd_block_cmd_disk_play(0, fad, (int32_t)left) != 0) return false;
    uint8_t *p = (uint8_t *)dst;
    while (left > 0) {
        uint32_t n;
        while ((n = (uint32_t)cd_block_cmd_sector_number_get(0)) == 0) { }
        if (n > left) n = left;
        if (!disc_transfer(p, n)) return false;
        p += n * 2048u;
        left -= n;
    }
    return true;
}

static void
_cdfs_sector(sector_t sector, sector_buffer_t *buf)
{
    (void)disc_read(LBA2FAD(sector), buf, 2048u);
}

const cdfs_filelist_t *
disc_files(void)
{
    static cdfs_filelist_t fl;
    static bool ok;
    if (!ok) {
        cdfs_filelist_entry_t * const e = cdfs_entries_alloc(-1);
        if (e == NULL) return NULL;
        static sector_buffer_t sec __aligned(4);
        static const cdfs_config_t cfg = { .sector_read = _cdfs_sector, .sectors = &sec, .sector_count = 1 };
        cdfs_config_set(&cfg);
        cdfs_filelist_init(&fl, e, -1);
        cdfs_filelist_root_read(&fl);
        ok = true;
    }
    return &fl;
}

const cdfs_filelist_entry_t *
disc_find(const char *name, uint32_t len, uint32_t want)
{
    const cdfs_filelist_t * const fl = disc_files();
    if (fl == NULL) return NULL;
    for (uint32_t i = 0; i < fl->entries_count; i++) {
        if (memcmp(fl->entries[i].name, name, len) != 0) continue;
        return fl->entries[i].size < want ? NULL : &fl->entries[i];
    }
    return NULL;
}

static bool
_cd_read(const char *name, uint32_t len, void *dst, uint32_t want)
{
    const cdfs_filelist_entry_t *e = disc_find(name, len, want);
    if (e == NULL) return false;
    const uint32_t sectors = (e->size + CDFS_SECTOR_SIZE - 1) / CDFS_SECTOR_SIZE;
    return disc_read(e->starting_fad, dst, sectors * CDFS_SECTOR_SIZE);
}

bool
audio_load(void *lwram_base)
{
    uint8_t * const stage = (uint8_t *)lwram_base + SND_LWRAM_OFF;
    /* the resident bank through low work RAM into sound RAM; then the lines over it */
    if (!_cd_read("SNDRES.DAT", 10, stage, SND_RES_SIZE)) return false;
    volatile uint16_t * const d = (volatile uint16_t *)SRAM(SND_SRAM_RES);
    const uint16_t * const s = (const uint16_t *)stage;
    for (uint32_t i = 0; i < SND_RES_SIZE / 2; i++) d[i] = s[i];
    volatile uint16_t * const ring = (volatile uint16_t *)SRAM(0);
    for (uint32_t i = 0; i < VOICE_RING; i++) ring[i] = 0;
    const cdfs_filelist_entry_t *e = disc_find("SOUND.DAT", 9, SND_DAT_SIZE);
    if (e == NULL) return false;
    _dat_fad = e->starting_fad;
    _lw = stage;                    /* the bank's been copied out: the lines are read over it */
    return true;
}

/* OCT and FNS for a sample of `rate` Hz played at pitch Q10 */
static uint16_t
_oct_fns(uint32_t rate, int32_t pitch)
{
    uint32_t r = (uint32_t)(((uint64_t)rate * (uint32_t)pitch << 16) / (44100u << 10));   /* Q16 of 44.1 kHz */
    int32_t oct = 0;
    if (r == 0) r = 1;
    while (r < 65536u && oct > -8) { r <<= 1; oct--; }
    while (r >= 131072u && oct < 7) { r >>= 1; oct++; }
    const uint32_t fns = (r - 65536u) >> 6;
    return (uint16_t)((((uint32_t)oct & 0xF) << 11) | (fns & 0x3FF));
}

static uint8_t
_dipan(int32_t pan)
{
    if (pan > AUDIO_PAN_MAX) pan = AUDIO_PAN_MAX;
    if (pan < -AUDIO_PAN_MAX) pan = -AUDIO_PAN_MAX;
    if (pan == 0) return 0;
    /* the level falls on the far side; bit 4 picks the side */
    return pan > 0 ? (uint8_t)(PAN_SIDE_RIGHT ^ 0x10) | (uint8_t)pan : (uint8_t)PAN_SIDE_RIGHT | (uint8_t)(-pan);
}

/* key a slot off. The SCSP acts on KYONEX once a sample (22.7 us): an off and an on in the same
 * sample never reach a slot that was on, which goes on looping its last sound's silence (the silent
 * footsteps, 2026-12-15: every reused slot, now and then). So slots go off as soon as their sound's
 * done, and one taken while still sounding is given a few samples off before it's keyed on again. */
static void
_slot_off(uint8_t slot, bool settle)
{
    const bool was = _busy;
    _busy = true;
    scsp_slot_kyonb_set(slot, false);
    scsp_slot_kyonex_execute();
    if (settle) {
        volatile uint16_t * const r = (volatile uint16_t *)0x25B00400UL;   /* a common register */
        for (uint32_t i = 0; i < 64; i++) (void)*r;                         /* ~0.1 ms over the bus */
    }
    _busy = was;
}

/* a slot's registers set and keyed on */
static void
_slot_key(uint8_t slot, uint32_t sa, bool pcm8, bool loop, uint16_t lsa, uint16_t lea, uint16_t octfns, uint8_t tl,
          uint8_t dipan, uint8_t d1r, uint8_t rr, uint8_t imxl)
{
    const bool was = _busy;
    _busy = true;
    scsp_slot_regs_t r = { 0 };
    r.lpctl = loop ? 1 : 0;
    r.pcm8b = pcm8 ? 1 : 0;
    r.sa_high = (sa >> 16) & 0xF;
    r.sa = sa & 0xFFFF;
    r.lsa = lsa;
    r.lea = lea;
    r.ar = 31;
    r.d1r = d1r;
    r.d2r = d1r;
    r.krs = 15;
    r.rr = rr;
    r.tl = tl;
    r.oct = (octfns >> 11) & 0xF;
    r.fns = octfns & 0x3FF;
    r.isel = 0;
    r.imxl = imxl;
    r.disdl = 7;
    r.dipan = dipan;
    r.efsdl = _ef[slot] >> 5;
    r.efpan = _ef[slot] & 31;
    _dp[slot] = dipan;
    for (uint8_t w = 1; w < SCSP_SLOT_WORD_COUNT; w++) scsp_slot_word_set(slot, w, r.raw[w]);
    scsp_slot_word_set(slot, 0, r.raw[0]);
    scsp_slot_kyonb_set(slot, true);
    scsp_slot_kyonex_execute();
    _busy = was;
}

static void
_slot_start(uint8_t slot, uint32_t sa, bool pcm8, bool loop, uint16_t lsa, uint16_t lea, uint16_t octfns, uint8_t tl, uint8_t dipan)
{
    const bool was_on = slot == VOICE_SLOT || (_slot_on & (1u << slot)) != 0;
    if (was_on) _slot_off(slot, true);
    if (slot != VOICE_SLOT) _slot_on |= 1u << slot;
    _slot_key(slot, sa, pcm8, loop, lsa, lea, octfns, tl, dipan, 0, 31, 0);
}

static void
_play_now(uint32_t smp, int32_t vol, int32_t pan, int32_t pitch)
{
    if (smp >= SND_NSMP || vol <= 0) return;
    if (vol > 256) vol = 256;
    if (pitch < 128) pitch = 128;
    /* a free slot, else the one that frees soonest */
    uint8_t slot = 0;
    uint32_t best = 0xFFFFFFFF;
    for (uint32_t k = 0; k < AUDIO_SLOTS - 1; k++) {
        const uint8_t s = (uint8_t)(1 + (_slot_next + k - 1) % (AUDIO_SLOTS - 1));
        if ((int32_t)(_slot_end[s] - _vb) <= 0) { slot = s; break; }
        if (_slot_end[s] < best) { best = _slot_end[s]; slot = s; }
    }
    _slot_next = slot % (AUDIO_SLOTS - 1) + 1;
    const uint32_t len = snd_smp[smp][1];
    _slot_end[slot] = _vb + (uint32_t)(((uint64_t)len * 60 * 1024) / (22050u * (uint32_t)pitch)) + 2;
    /* once through, then round and round the silence after it (a slot left to run off the end
     * of a one-shot sample sang a tone at half its sample rate, the high whine on the stairs) */
    _slot_start(slot, SND_SRAM_RES + snd_smp[smp][0], true, true, (uint16_t)len, (uint16_t)(len + SND_SILENT_TAIL - 1),
                _oct_fns(22050, pitch), snd_tl[vol], _dipan(pan));
}

void
audio_wind(int32_t vol)
{
    if (_lw == NULL) return;
    if (vol <= 0) {
        if (_wind_on) _slot_off(WIND_SLOT, false);
        _wind_on = false;
        return;
    }
    if (vol > 256) vol = 256;
    _wind_vol = vol;
    if (!_wind_on) {
        _slot_start(WIND_SLOT, SND_SRAM_RES + SND_WIND_OFF, true, true, 0, (uint16_t)(SND_WIND_LEN - 1),
                    _oct_fns(SND_WIND_RATE, 1024), snd_tl[vol], 0);
        _wind_on = true;
    } else {
        scsp_slot_word_set(WIND_SLOT, 6, snd_tl[vol]);   /* TL alone (STWINH, SDIR 0) */
    }
}

void
audio_wind_cut(uint32_t bark, uint32_t vblanks)
{
    _wind_cut_bark = (int32_t)bark;
    _wind_cut_vb = vblanks;
}

void
audio_play(uint32_t smp, int32_t vol, int32_t pan, int32_t pitch, uint32_t delay)
{
    if (delay == 0) { _play_now(smp, vol, pan, pitch); return; }
    if (_ndelayed >= DELAYED_MAX) return;
    delayed_t *d = &_delayed[_ndelayed++];
    d->at = _vb + delay; d->smp = smp; d->vol = (int16_t)vol; d->pan = (int16_t)pan; d->pitch = (int16_t)pitch;
}

static uint32_t
_isqrt(uint32_t v)
{
    uint32_t r = 0, b = 1u << 30;
    while (b > v) b >>= 2;
    while (b) {
        if (v >= r + b) { v -= r + b; r = (r >> 1) + b; } else r >>= 1;
        b >>= 2;
    }
    return r;
}

void
audio_play_at(uint32_t smp, int32_t vol, int32_t pitch, int32_t x, int32_t y, int32_t z,
              int32_t cx, int32_t cy, int32_t cz, int32_t s, int32_t c)
{
    const int32_t dx = x - cx, dy = y - cy, dz = z - cz;
    const uint32_t d = _isqrt((uint32_t)((dx * dx + dy * dy + dz * dz) >> 4)) << 2;   /* Q10 */
    /* full within a metre, then falling as 1/d */
    const int32_t v = d <= 1024 ? vol : (int32_t)(((int64_t)vol * 1024) / (int32_t)d);
    /* the camera's right is (c, -s) in (x, z) (yaw 0 looks along -z): pan by the sine of the
     * bearing, by the constant-power law (the far side down 20 log tan, 3 dB a DIPAN step): ahead
     * is centred, 30 degrees off is 8 dB down on the far side, straight to one side is that side only */
    static const uint8_t law[17] = { 0, 0, 1, 1, 1, 1, 2, 2, 3, 3, 3, 4, 5, 6, 7, 9, 15 };
    const int32_t side = (int32_t)(((int64_t)dx * c - (int64_t)dz * s) >> 14);
    const int32_t hd = (int32_t)_isqrt((uint32_t)((dx * dx + dz * dz) >> 4)) << 2;
    int32_t k = hd > 0 ? ((side < 0 ? -side : side) * 16) / hd : 0;
    if (k > 16) k = 16;
    const int32_t pan = side < 0 ? -(int32_t)law[k] : (int32_t)law[k];
    _play_now(smp, v, pan, pitch);
}

static bool _v_src_on(void) { return _v_live; }

static uint8_t *
_buf(int32_t b)
{
    return _lw + (b == 2 ? 2u * VBUF_BYTES : (uint32_t)b * VBUF_BYTES);
}

static uint32_t
_nsec(uint32_t bark)
{
    return ((snd_bark[bark][1] + 1u) / 2u + SECTOR - 1u) / SECTOR;
}

/* a read off the disc into buffer b (the CD block's partition 0, as cd_block_sectors_read uses it).
 * Only with no read under way. */
static bool
_cd_start(int32_t b, uint32_t sector, uint32_t nsec)
{
    if (cd_block_cmd_selector_reset(0, 0) != 0) return false;
    if (cd_block_cmd_cd_dev_connection_set(0) != 0) return false;
    if (cd_block_cmd_disk_play(0, _dat_fad + sector, (int32_t)nsec) != 0) return false;
    _cd_buf = b;
    _cd_left = nsec;
    _cd_idle = 0;
    return true;
}

/* sectors that have come in, a few a frame, into their buffer */
static void
_cd_drain(void)
{
    if (_cd_left == 0) return;
    uint32_t n = (uint32_t)cd_block_cmd_sector_number_get(0);
    if (n == 0) return;
    if (n > SECTORS_A_FRAME) n = SECTORS_A_FRAME;
    if (n > _cd_left) n = _cd_left;
    uint8_t * const dst = _cd_buf == 2 ? _buf(2) : _buf(_cd_buf) + _vb_[_cd_buf].got * SECTOR;
    if (!disc_transfer(dst, n)) return;
    _cd_left -= n;
    if (_cd_buf != 2) _vb_[_cd_buf].got += n;
    if (_cd_left == 0) _cd_buf = -1;
}

/* the buffer holding (or reading) a line, or -1 */
static int32_t
_holding(int32_t bark)
{
    for (int32_t b = 0; b < 2; b++) if (_vb_[b].bark == bark) return b;
    return -1;
}

/* a buffer to read a new line into: not the one being spoken, else the one asked for longest ago */
static int32_t
_spare(void)
{
    if (_pb >= 0 && _v_src_on()) return 1 - _pb;
    return _vb_[0].used <= _vb_[1].used ? 0 : 1;
}

/* begin speaking the line in buffer b (it may still be coming in) */
static void
_play_from(int32_t b)
{
    const uint32_t bark = (uint32_t)_vb_[b].bark;
    _pb = b;
    _vb_[b].used = ++_use_n;
    _v_n = snd_bark[bark][1];
    _v_rate = snd_bark[bark][2];
    _v_wr = 0;
    _v_pred = 0;
    _v_idx = 0;
    _v_on = false;
    _v_live = true;
}

void
audio_bark(uint32_t bark)
{
    if (_lw == NULL || bark >= SND_NBARK) return;
    _slot_off(VOICE_SLOT, false);
    _v_on = false;
    _v_live = false;
    const int32_t b = _holding((int32_t)bark);
    if (b >= 0) { _want_play = -1; _play_from(b); return; }
    _want_play = (int32_t)bark;     /* read (then spoken) by audio_update once the disc is free */
}

void
audio_prefetch(uint32_t bark)
{
    if (_lw == NULL || bark >= SND_NBARK || _holding((int32_t)bark) >= 0) return;
    if (_want_play == (int32_t)bark) return;
    _want_pre = (int32_t)bark;
}

bool
audio_bark_busy(void)
{
    return _v_live || _want_play >= 0;
}

bool
audio_bark_sounding(void)
{
    return _v_on;
}

int32_t
audio_bark_at(void)
{
    return _v_on ? (int32_t)(_vb - _v_t0) : -1;
}

/* decode the line up to sample `to` (or its end, then silence) into the ring */
static void
_voice_fill(uint32_t to)
{
    volatile uint16_t * const ring = (volatile uint16_t *)SRAM(0);
    const uint8_t * const src = _buf(_pb);
    int32_t pred = _v_pred, idx = _v_idx;
    uint32_t i = _v_wr;
    for (; i < to; i++) {
        int16_t out = 0;
        if (i < _v_n) {
            const uint8_t b = src[i >> 1];
            const uint32_t c = (i & 1) ? (b & 15u) : (b >> 4);
            const int32_t step = _ima_step[idx];
            int32_t diff = step >> 3;
            if (c & 4) diff += step;
            if (c & 2) diff += step >> 1;
            if (c & 1) diff += step >> 2;
            pred = (c & 8) ? pred - diff : pred + diff;
            if (pred > 32767) pred = 32767;
            if (pred < -32768) pred = -32768;
            idx += _ima_idx[c & 7];
            if (idx < 0) idx = 0;
            if (idx > 88) idx = 88;
            out = (int16_t)pred;
        }
        ring[i & (VOICE_RING - 1)] = (uint16_t)out;
    }
    _v_wr = i;
    _v_pred = pred;
    _v_idx = idx;
}

void
audio_update(void)
{
    /* effect slots whose sound is over: off now, so they're off long before they're needed again */
    for (uint8_t sl = 1; sl < AUDIO_SLOTS; sl++) {
        if ((_slot_on & (1u << sl)) && (int32_t)(_slot_end[sl] - _vb) <= 0) {
            _slot_off(sl, false);
            _slot_on &= ~(1u << sl);
        }
    }
    /* delayed effects whose time has come */
    for (uint32_t i = 0; i < _ndelayed; ) {
        if ((int32_t)(_delayed[i].at - _vb) <= 0) {
            _play_now(_delayed[i].smp, _delayed[i].vol, _delayed[i].pan, _delayed[i].pitch);
            _delayed[i] = _delayed[--_ndelayed];
        } else i++;
    }
    _cd_drain();
    _cd_idle++;
    if (_cd_left == 0) {
        /* the disc is free: the line asked for, else one to read ahead, else (now and then) a sector */
        if (_want_play >= 0) {
            const int32_t b = _spare();
            const uint32_t bark = (uint32_t)_want_play;
            _vb_[b].bark = -1;
            if (_cd_start(b, snd_bark[bark][0] / SECTOR, _nsec(bark))) {
                _vb_[b].bark = (int32_t)bark; _vb_[b].got = 0; _vb_[b].nsec = _cd_left;
                _want_play = -1;
                _play_from(b);
            }
        } else if (_want_pre >= 0) {
            const int32_t b = _spare();
            const uint32_t bark = (uint32_t)_want_pre;
            if (_holding(_want_pre) >= 0) _want_pre = -1;
            else {
                _vb_[b].bark = -1;
                if (_cd_start(b, snd_bark[bark][0] / SECTOR, _nsec(bark))) {
                    _vb_[b].bark = (int32_t)bark; _vb_[b].got = 0; _vb_[b].nsec = _cd_left;
                    _vb_[b].used = ++_use_n;
                    _want_pre = -1;
                }
            }
        } else if (_cd_idle > KEEPALIVE_VB / 2) {    /* (audio_update runs at 30 fps) */
            (void)_cd_start(2, 0, 1);
        }
    }
    if (!_v_live) return;
    const vbuf_t *vb = &_vb_[_pb];
    if (_wind_on && _v_on && _vb_[_pb].bark == _wind_cut_bark) {
        const uint32_t in = _vb - _v_t0;
        if (in >= _wind_cut_vb) {
            audio_wind(0);              /* (the door slammed on it) */
            _wind_cut_bark = -1;
        } else if (in + WIND_DIP_VB > _wind_cut_vb) {
            /* the door all but shut: less of the wind gets in (TL only; _wind_vol kept) */
            const int32_t left = (int32_t)(_wind_cut_vb - in);           /* WIND_DIP_VB .. 1 */
            const int32_t f = WIND_DIP_TO + ((256 - WIND_DIP_TO) * left) / WIND_DIP_VB;
            scsp_slot_word_set(WIND_SLOT, 6, snd_tl[(_wind_vol * f) >> 8]);
        }
    }
    if (!_v_on) {
        if (vb->got < vb->nsec && vb->got < LEAD_SECTORS) return;     /* still coming off the disc */
        _voice_fill(VOICE_START);
        _slot_start(VOICE_SLOT, 0, false, true, 0, (uint16_t)(VOICE_RING - 1), _oct_fns(_v_rate, 1024), snd_tl[256], 0);
        _v_t0 = _vb;
        _v_on = true;
        return;
    }
    /* where it's playing: its rate against 59.94 vblanks a second */
    const uint32_t played = (uint32_t)(((uint64_t)(_vb - _v_t0) * _v_rate * 1000u) / 59940u);
    if (played >= _v_n + 1024) {
        _slot_off(VOICE_SLOT, false);
        _v_live = false;
        _v_on = false;
        return;
    }
    uint32_t to = played + VOICE_AHEAD;
    if (to > _v_n + VOICE_AHEAD) to = _v_n + VOICE_AHEAD;     /* silence after the end, till key-off */
    if (vb->got < vb->nsec && to > vb->got * SECTOR_SMP) to = vb->got * SECTOR_SMP;   /* only what's in */
    if (to > _v_wr) _voice_fill(to);
}

/* ---------------------------------------------------------------- the music box */
/* (in the vblank interrupt) the notes whose time has come: each on the next of its slots, the one
 * there (still ringing) let go first */
static void
_mus_tick(void)
{
    const uint32_t now = _vb - (uint32_t)_mus_t0;
    if ((int32_t)now < 0) return;
    if (_mus_i >= CAROL_NEV) {
        /* the end: the last chord let go, slowly; then the music's done */
        if (now < carol_ev[CAROL_NEV - 1].vb + MUS_TAIL) return;
        for (uint8_t k = 0; k < MUS_SLOTS; k++) {
            const uint8_t slot = (uint8_t)(MUS_SLOT0 + k);
            if (!(_mus_on & (1u << slot))) continue;
            scsp_slot_word_set(slot, 5, (uint16_t)(0x0F << 10 | MUS_FADE_RR));    /* KRS off, DL 0, RR */
            scsp_slot_kyonb_set(slot, false);
        }
        scsp_slot_kyonex_execute();
        _mus_on = 0;
        _mus_t0 = -2;                   /* (done: never again) */
        return;
    }
    while (_mus_i < CAROL_NEV && carol_ev[_mus_i].vb <= now) {
        const carol_ev_t *e = &carol_ev[_mus_i++];
        const uint8_t slot = (uint8_t)(MUS_SLOT0 + _mus_next);
        _mus_next = (_mus_next + 1) % MUS_SLOTS;
        if (_mus_on & (1u << slot)) _slot_off(slot, true);
        _mus_on |= 1u << slot;
        _slot_key(slot, SND_SRAM_RES + carol_smp[e->smp][0], true, true, (uint16_t)carol_smp[e->smp][1],
                  (uint16_t)carol_smp[e->smp][2], e->octfns, e->tl, _dipan(e->pan), e->d1r, MUS_RR, MUS_IMXL);
    }
}

void
audio_music(uint32_t delay)
{
    if (_lw == NULL || _mus_t0 != -1) return;
    /* the reverb's return: EFREG 14 on the left, 15 on the right, through slots 14 and 15's EFSDL
     * (whatever they're playing keeps its own level and pan) */
    _busy = true;
    _ef[14] = (uint8_t)(MUS_EFSDL << 5 | _dipan(-AUDIO_PAN_MAX));
    _ef[15] = (uint8_t)(MUS_EFSDL << 5 | _dipan(AUDIO_PAN_MAX));
    for (uint8_t sl = 14; sl <= 15; sl++)
        scsp_slot_word_set(sl, 11, (uint16_t)(7u << 13 | (uint32_t)_dp[sl] << 8 | _ef[sl]));
    _mus_i = 0;
    _mus_next = 0;
    _mus_t0 = (int32_t)(_vb + delay);
    _busy = false;
}
