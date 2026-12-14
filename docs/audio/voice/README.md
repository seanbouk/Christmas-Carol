# Voice samples

Designed with fal's ElevenLabs v3 voice design (`~/.claude/tools/fal/fal_voice_design.py`), three previews each.
Each `.json` holds the prompt's result: every preview's `generated_voice_id`, and the saved `voice_id`.
To speak a line with one, use `fal_tts.py <out.mp3> <voice id> "<text>"` ($0.10 per 1,000 characters).

- `scrooge_0..2.mp3`: an old, thin, reedy, nasal, querulous voice, wheezy and sneering (the brief was in the
  manner of Wilfrid Brambell, described by qualities rather than by name). Seed 7.
- `marley_0..2.mp3`: dry: a deep, hollow, slow 1830s City of London merchant, from beyond the grave. Seed 11.
- `marley_N_revverb.mp3`: the same with a heavy, wet reverse reverb (the room swells into each word, plus a
  shorter forward tail), made locally: `python tools/audio/reverse_reverb.py <in> <out.wav> [wet 0.75] [swell 2.5]`.
