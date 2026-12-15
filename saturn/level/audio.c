/* The level's sound: see audio.h.
 *
 * Sound RAM (512 KiB, the SCSP's):
 *   0x00000-0x1FFFF  the voice ring: 65536 16-bit samples at 11025 Hz (5.9 s), played by slot 0 on
 *                    a loop; the line is decoded from IMA ADPCM a little ahead of where it's playing
 *   (low work RAM, from SND_LWRAM_OFF: the line being spoken, read off the disc as it's asked for. The
 *   drive gives ~27 times what a line needs, so it plays once its first 1.5 s are in, ~0.2-0.4 s after)
 *   0x20000-         the resident bank: signed 8-bit samples at 22050 Hz (footsteps, creaks)
 *   0x78000-0x7BFFF  the effects DSP's ring (idle: see audio_hw_init)
 * Slots 1..AUDIO_SLOTS-1 play effects, round robin, the oldest taken when all are busy. */
#include <yaul.h>

#include <string.h>

#include <cd-block/cmd.h>

#include "audio.h"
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
#define AUDIO_SLOTS 24
#define DELAYED_MAX 8
/* DIPAN's side bit: set, the level falls on the left (the sound moves right). Checked against
 * Mednafen's output (saturn/level: TEST_SND) */
#define PAN_SIDE_RIGHT 0x10

static volatile uint32_t _vb;       /* vblanks since boot */
static uint8_t *_vbuf;              /* the line being spoken, read into low work RAM */
static uint32_t _dat_fad;           /* SOUND.DAT on the disc */

static uint32_t _slot_end[AUDIO_SLOTS];   /* vblank each effect slot is free again */
static uint32_t _slot_next = 1;

typedef struct { uint32_t at, smp; int16_t vol, pan, pitch; } delayed_t;
static delayed_t _delayed[DELAYED_MAX];
static uint32_t _ndelayed;

/* the line being spoken */
static bool _v_on;
static uint32_t _v_n, _v_wr, _v_t0;       /* its samples; decoded so far; the vblank it started */
static const uint8_t *_v_src;
static int32_t _v_pred, _v_idx;
/* its reading: sectors of it in the buffer, of how many; the disc read under way (sectors still to
 * come); the line asked for next, held till that read's done (so no old sector lands in a new line) */
static uint32_t _v_got, _v_nsec, _cd_left;
static int32_t _v_next = -1;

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
    scsp_rbl_rbp_set(scsp_rbl_rbp_pack(0, 0x78000));
    scsp_mvol_set(scsp_mvol_pack(true, false, 15));
}

void
audio_vblank(void)
{
    _vb++;
}

static const cdfs_filelist_entry_t *
_cd_find(const cdfs_filelist_t *fl, const char *name, uint32_t len, uint32_t want)
{
    for (uint32_t i = 0; i < fl->entries_count; i++) {
        if (memcmp(fl->entries[i].name, name, len) != 0) continue;
        return fl->entries[i].size < want ? NULL : &fl->entries[i];
    }
    return NULL;
}

static bool
_cd_read(const cdfs_filelist_t *fl, const char *name, uint32_t len, void *dst, uint32_t want)
{
    const cdfs_filelist_entry_t *e = _cd_find(fl, name, len, want);
    if (e == NULL) return false;
    const uint32_t sectors = (e->size + CDFS_SECTOR_SIZE - 1) / CDFS_SECTOR_SIZE;
    return cd_block_sectors_read(e->starting_fad, dst, sectors * CDFS_SECTOR_SIZE) == 0;
}

bool
audio_load(void *lwram_base)
{
    static cdfs_filelist_t filelist;
    cdfs_filelist_entry_t * const entries = cdfs_entries_alloc(-1);
    if (entries == NULL) return false;
    cdfs_filelist_init(&filelist, entries, -1);
    cdfs_filelist_root_read(&filelist);
    uint8_t * const stage = (uint8_t *)lwram_base + SND_LWRAM_OFF;
    /* the resident bank through low work RAM into sound RAM; then the lines over it */
    if (!_cd_read(&filelist, "SNDRES.DAT", 10, stage, SND_RES_SIZE)) return false;
    volatile uint16_t * const d = (volatile uint16_t *)SRAM(SND_SRAM_RES);
    const uint16_t * const s = (const uint16_t *)stage;
    for (uint32_t i = 0; i < SND_RES_SIZE / 2; i++) d[i] = s[i];
    volatile uint16_t * const ring = (volatile uint16_t *)SRAM(0);
    for (uint32_t i = 0; i < VOICE_RING; i++) ring[i] = 0;
    const cdfs_filelist_entry_t *e = _cd_find(&filelist, "SOUND.DAT", 9, SND_DAT_SIZE);
    if (e == NULL) return false;
    _dat_fad = e->starting_fad;
    _vbuf = stage;                  /* the bank's been copied out: the lines are read over it */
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

static void
_slot_start(uint8_t slot, uint32_t sa, bool pcm8, bool loop, uint16_t lsa, uint16_t lea, uint16_t octfns, uint8_t tl, uint8_t dipan)
{
    scsp_slot_kyonb_set(slot, false);
    scsp_slot_kyonex_execute();
    scsp_slot_regs_t r = { 0 };
    r.kyonb = 0;
    r.sbctl = 0;
    r.ssctl = 0;
    r.lpctl = loop ? 1 : 0;
    r.pcm8b = pcm8 ? 1 : 0;
    r.sa_high = (sa >> 16) & 0xF;
    r.sa = sa & 0xFFFF;
    r.lsa = lsa;
    r.lea = lea;
    r.ar = 31;
    r.d1r = 0;
    r.d2r = 0;
    r.eghold = 0;
    r.krs = 15;
    r.dl = 0;
    r.rr = 31;
    r.lpslnk = 0;
    r.stwinh = 0;
    r.sdir = 0;
    r.tl = tl;
    r.mdl = 0;
    r.oct = (octfns >> 11) & 0xF;
    r.fns = octfns & 0x3FF;
    r.disdl = 7;
    r.dipan = dipan;
    r.efsdl = 0;
    r.efpan = 0;
    for (uint8_t w = 1; w < SCSP_SLOT_WORD_COUNT; w++) scsp_slot_word_set(slot, w, r.raw[w]);
    scsp_slot_word_set(slot, 0, r.raw[0]);
    scsp_slot_kyonb_set(slot, true);
    scsp_slot_kyonex_execute();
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

/* the line's sectors off the disc into the buffer (the CD block's partition 0, as
 * cd_block_sectors_read uses it). Only called with no read under way. */
static bool
_cd_start(uint32_t bark)
{
    const uint32_t nsec = ((snd_bark[bark][1] + 1) / 2 + SECTOR - 1) / SECTOR;
    if (cd_block_cmd_selector_reset(0, 0) != 0) return false;
    if (cd_block_cmd_cd_dev_connection_set(0) != 0) return false;
    if (cd_block_cmd_disk_play(0, _dat_fad + snd_bark[bark][0] / SECTOR, (int32_t)nsec) != 0) return false;
    _cd_left = nsec;
    return true;
}

/* sectors that have come in, a few a frame: into the line's buffer, or dropped if the line's been
 * replaced (its read still has to finish) */
static void
_cd_drain(void)
{
    if (_cd_left == 0) return;
    uint32_t n = (uint32_t)cd_block_cmd_sector_number_get(0);
    if (n == 0) return;
    if (n > SECTORS_A_FRAME) n = SECTORS_A_FRAME;
    if (n > _cd_left) n = _cd_left;
    const bool keep = _v_next < 0 && _v_src != NULL;
    uint8_t * const dst = _vbuf + (keep ? _v_got * SECTOR : 0);
    if (cd_block_transfer_data(0, 0, dst, n * SECTOR) != 0) return;
    _cd_left -= n;
    if (keep) _v_got += n;
}

void
audio_bark(uint32_t bark)
{
    if (_vbuf == NULL || bark >= SND_NBARK) return;
    scsp_slot_kyonb_set(VOICE_SLOT, false);
    scsp_slot_kyonex_execute();
    _v_on = false;
    _v_src = NULL;
    _v_next = (int32_t)bark;        /* started by audio_update once the disc is free */
}

bool
audio_bark_busy(void)
{
    return _v_src != NULL || _v_next >= 0;
}

/* decode the line up to sample `to` (or its end, then silence) into the ring */
static void
_voice_fill(uint32_t to)
{
    volatile uint16_t * const ring = (volatile uint16_t *)SRAM(0);
    int32_t pred = _v_pred, idx = _v_idx;
    uint32_t i = _v_wr;
    for (; i < to; i++) {
        int16_t out = 0;
        if (i < _v_n) {
            const uint8_t b = _v_src[i >> 1];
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
    /* delayed effects whose time has come */
    for (uint32_t i = 0; i < _ndelayed; ) {
        if ((int32_t)(_delayed[i].at - _vb) <= 0) {
            _play_now(_delayed[i].smp, _delayed[i].vol, _delayed[i].pan, _delayed[i].pitch);
            _delayed[i] = _delayed[--_ndelayed];
        } else i++;
    }
    _cd_drain();
    if (_v_next >= 0 && _cd_left == 0 && _cd_start((uint32_t)_v_next)) {
        const uint32_t bark = (uint32_t)_v_next;
        _v_next = -1;
        _v_src = _vbuf;
        _v_n = snd_bark[bark][1];
        _v_nsec = _cd_left;
        _v_got = 0;
        _v_wr = 0;
        _v_pred = 0;
        _v_idx = 0;
    }
    if (_v_src == NULL) return;
    if (!_v_on) {
        if (_v_got < _v_nsec && _v_got < LEAD_SECTORS) return;     /* still coming off the disc */
        _voice_fill(VOICE_START);
        _slot_start(VOICE_SLOT, 0, false, true, 0, (uint16_t)(VOICE_RING - 1), _oct_fns(11025, 1024), snd_tl[256], 0);
        _v_t0 = _vb;
        _v_on = true;
        return;
    }
    /* where it's playing: 11025 Hz against 59.94 vblanks a second */
    const uint32_t played = (uint32_t)(((uint64_t)(_vb - _v_t0) * 11025u * 1000u) / 59940u);
    if (played >= _v_n + 1024) {
        scsp_slot_kyonb_set(VOICE_SLOT, false);
        scsp_slot_kyonex_execute();
        _v_src = NULL;
        _v_on = false;
        return;
    }
    uint32_t to = played + VOICE_AHEAD;
    if (to > _v_n + VOICE_AHEAD) to = _v_n + VOICE_AHEAD;     /* silence after the end, till key-off */
    if (_v_got < _v_nsec && to > _v_got * SECTOR_SMP) to = _v_got * SECTOR_SMP;   /* only what's in */
    if (to > _v_wr) _voice_fill(to);
}
