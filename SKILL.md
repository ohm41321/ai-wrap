---
name: ai-wrap
description: Build AI Wrap, a yearly recap page (in the manner of Spotify Wrapped) from every local Claude Code and Codex session - hours per project, tokens, models, busiest hours, streaks, records, repeated phrases, agents working at once - drawn as a woven cloth, with an anonymous version and a 9:16 picture to share. Reads local files only and sends nothing anywhere. Use for "AI Wrap", "AI Wrapped", "ทอปี", "สรุปปี", "wrapped ของ Claude / Codex", "ปีนี้ใช้ AI ไปเท่าไหร่", "ใช้ token ไปกี่ token", "ใช้เวลากับโปรเจกต์ไหนมากที่สุด", or any question about the owner's own usage over a year. Not for the cost of one session.
---

# AI Wrap: a year of AI sessions as a cloth

The page is a cloth woven from real data: one band of warp per day (orange Claude, indigo Codex), one band of weft
per hour of the day (fuchsia, how much the owner typed). Everything under it explains that cloth.

## Run it

```bash
python3 scripts/collect.py --year 2026            # reads every session, writes ~/ai-wrap/2026/wrap.json
python3 scripts/render.py ~/ai-wrap/2026 --open    # index.html, private, with project names
python3 scripts/render.py ~/ai-wrap/2026 --share   # share.html, no names, no phrases
```

On Windows write `python` for `python3`; the rest is the same, `~` included. In WSL, run it once inside and once outside:
each side keeps its own sessions.

Python 3.9 or newer, standard library only. The first run reads everything (18.5 GB took 15 s with 12 workers); later
runs read only the files that changed. `--out` writes somewhere else. `--tz` sets another time zone for the days
and hours on the page; the estimate stays the same, except for a day that New Year cuts in two there. Windows has no
time zone data: only there, and only for `--tz`, run `python -m pip install tzdata` first.

## Make it personal

1. Read `wrap.json`. Look for what is true of this owner only: a project that took over one month, an odd habit in
   `talk`, a record with a story. Skip what every heavy user has.
2. Write `~/ai-wrap/<year>/story.json`: any of the keys in `STORY` in `scripts/render.py` (a headline and a note per
   section, plus `persona` and `persona_note`, and `card`, the persona on the picture for others). Write in the owner's
   language, short, warm, no praise. Save it as UTF-8 (in Windows PowerShell 5, `>` and `Out-File` do not).
3. Every number must be a placeholder, `{path|format}`, filled from `wrap.json` or from `derive()` (`x.*`). Formats:
   `big`, `int`, `dur` (a length of time with its unit, minutes below an hour), `h` (hours without the unit), `pct`, `x`,
   `date`, `time`, `usd`. A typed-in digit is refused, so a sentence cannot go stale.
4. Render, then look at the page at a phone width and a desktop width before showing it.

Two folders that are one project, or a name to show differently: `~/ai-wrap/<year>/aliases.json`,
`{"old-folder-name": "Shown name"}`, then collect again.

## Tell the owner

- What is an estimate. `coverage.estimated_share` is the part of the tokens that comes from Claude's daily log because
  the transcripts are gone; `coverage.estimate_error` is how far that method lands from known days.
- Claude Code deletes transcripts after 30 days unless `cleanupPeriodDays` in `~/.claude/settings.json` says otherwise.
  Suggest raising it; change it only when asked. Running `collect.py` now and then also keeps the year: the digest of a
  session stays in `.cache.sqlite` after the transcript is deleted. Do not delete that file.
- `collect.py` prints a line when Claude's log holds tokens it could not check. They are in no total: say so.
- `index.html` and `wrap.json` hold project names and the owner's own words. Only `share.html` and the saved picture
  (with the hide-names box ticked) are meant for others. While names are hidden, the picture shows
  `card` from `story.json`, or a default line, never `persona`: write `card` for strangers and read the picture before it
  is shared. Never upload either without being asked.

## Before changing a number

Read `references/metrics.md`: what each number means, and the traps that made earlier versions wrong. Then:

```bash
python3 scripts/check-skill.py
```

It builds small fake homes and compares every number that was once wrong. A new trap gets a new case there first.
The page is `assets/template.html`; fonts and GSAP are embedded, so it works offline. Motion is a layer: with reduced
motion, in print or without GSAP the finished page shows at once.
