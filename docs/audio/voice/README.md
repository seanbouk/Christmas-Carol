# Voice samples

Designed with fal's ElevenLabs v3 voice design (`~/.claude/tools/fal/fal_voice_design.py`), three previews each.
Each `.json` holds the prompt's result: every preview's `generated_voice_id`, and the saved `voice_id`.
To speak a line with one, use `fal_tts.py <out.mp3> <voice id> "<text>"` ($0.10 per 1,000 characters).

- `scrooge_0..2.mp3`: an old, thin, reedy, nasal, querulous voice, wheezy and sneering (the brief was in the
  manner of Wilfrid Brambell, described by qualities rather than by name). Seed 7.
- `marley_0..2.mp3`: dry: a deep, hollow, slow 1830s City of London merchant, from beyond the grave. Seed 11.
- `marley_N_revverb.mp3`: the same with a heavy, wet reverse reverb (the room swells into each word, plus a
  shorter forward tail), made locally: `python tools/audio/reverse_reverb.py <in> <out.wav> [wet 0.75] [swell 2.5]`.
- `scrooge2ref_0..2.mp3`, `scrooge2ref.json`: a re-design from `scrooge_2`'s take (as reference audio, prompt
  strength 0.15): fal keeps only a design's first preview as a voice, so `scrooge_2` itself can't speak new
  lines. Its saved voice `6qeNQsdtB4bQfCycAs6Z` (preview 0, the nearest of the three to `scrooge_2`) voices the
  barks (docs/audio/barks).
- `marley_0_revverb_clear.mp3` / `_wetter.mp3`: the reverse reverb with the dry voice laid over the top and
  the reverb ducked under it while he speaks (`reverse_reverb.py marley_0.mp3 out.wav 0.7 2.5 0.8 0.6`, and
  `0.85 2.5 0.6 0.4`). **The user prefers `_wetter`** (2026-12-14): that's the mix for Marley.
