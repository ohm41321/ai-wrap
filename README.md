# AI Wrap

Your year with Claude Code and Codex, woven into a cloth.

![A cloth woven from a made-up year: orange and indigo bands for days with Claude and Codex, fuchsia bands for the hours of the day](docs/cloth.png)

AI Wrap is an agent skill that reads every Claude Code and Codex session on your computer and builds a yearly recap
page, in the manner of Spotify Wrapped. Each day is a band of thread, orange for Claude and indigo for Codex, crossed by
the hours you typed in. Below the cloth: hours per project, tokens and what they went to, busiest hours, streaks,
records, the phrases you keep repeating, how many agents worked at once, and a 9:16 picture to share.

**The page is in Thai.** The pictures here come from a made-up year ([`docs/demo.py`](docs/demo.py)).

[ภาษาไทย](#ภาษาไทย)

## Install

```sh
npx skills add ohm41321/ai-wrap -g
```

Or by hand:

```sh
git clone https://github.com/ohm41321/ai-wrap.git "$HOME/.claude/skills/ai-wrap"   # Claude Code
git clone https://github.com/ohm41321/ai-wrap.git "$HOME/.codex/skills/ai-wrap"    # Codex
```

The same lines work in PowerShell on Windows.

Then ask your agent for "AI Wrap" or "a recap of my year with Claude and Codex". It collects the numbers,
writes headlines that fit your year and renders the page.

Without an agent, from the skill folder:

```sh
python3 scripts/collect.py --year 2026            # writes ~/ai-wrap/2026/wrap.json
python3 scripts/render.py ~/ai-wrap/2026 --open    # index.html, private
python3 scripts/render.py ~/ai-wrap/2026 --share   # share.html, for others
```

On Windows write `python` for `python3`.

## macOS, Windows and Linux

Python 3.9 or newer, no packages. Every change is tested on all three, with made-up sessions, and the page is drawn in
Chrome on each. It has been used on a real year on macOS only: if a number looks wrong on your system, please open an issue.

- **Windows**: `--tz` (another time zone than your own) needs `python -m pip install tzdata`. Nothing else does.
- **WSL**: Windows and WSL keep separate sessions. Run it in each; you get two recaps.
- **Linux**: the page brings its own Thai typeface, for systems without one.

![Two sections of the page: hours per project, and tokens per month](docs/sections.png)

## Private by default

- The scripts read local files only and send nothing anywhere. The finished page loads nothing from the internet.
- `index.html`, `wrap.json`, `story.json` and `.cache.sqlite` hold project names and your own words. Keep them to yourself.
- `share.html` is built from a list of what a stranger may see: no project names, no phrases, no program names. The saved
  picture hides project names unless you untick the box. Look at both before you post them.

## How far to trust the numbers

- Every token is counted once, although both tools write the same response several times and copy it into forked sessions.
- Claude Code deletes transcripts after 30 days unless `cleanupPeriodDays` in `~/.claude/settings.json` says otherwise.
  For deleted days the tokens are estimated from Claude's own daily log, and the page says how much is an estimate. Raise
  that setting, or run `collect.py` now and then, to keep the whole year.
- "Hands-on time" is the time between messages at most 15 minutes apart. It is an estimate of attention, not a timesheet.

Every definition, and every way an earlier version got it wrong: [`references/metrics.md`](references/metrics.md).

## Self-test

```sh
python3 scripts/check-skill.py
```

It builds small fake homes, runs the real scripts on them and compares the results with known answers.

## ภาษาไทย

AI Wrap คือ skill ที่อ่าน session ของ Claude Code และ Codex ทุกอันในเครื่อง แล้วสรุปทั้งปีเป็นหน้าเว็บแบบ Spotify Wrapped
ทอเป็นผ้าหนึ่งผืน ด้ายสีส้มคือวันที่ใช้ Claude สีครามคือวันที่ใช้ Codex และสีบานเย็นคือชั่วโมงที่คุณพิมพ์

```sh
npx skills add ohm41321/ai-wrap -g
```

จากนั้นพิมพ์บอก agent ว่า "AI Wrap" หรือ "สรุปปีนี้ใช้ AI ไปเท่าไหร่"

- อ่านเฉพาะไฟล์ในเครื่อง ไม่ส่งอะไรออกไปไหน
- `index.html` เป็นของส่วนตัว มีชื่อโปรเจกต์และข้อความของคุณ ถ้าจะแชร์ให้ใช้ `share.html` หรือภาพที่บันทึกจากหน้าเว็บโดยติ๊กซ่อนชื่อไว้ และดูอีกครั้งก่อนโพสต์
- Claude Code ลบ session เก่าหลัง 30 วัน ถ้าอยากได้ตัวเลขครบทั้งปี ให้เพิ่ม `cleanupPeriodDays` ใน `~/.claude/settings.json` ส่วนที่หายไปแล้วจะใช้ค่าประมาณ และหน้าเว็บบอกไว้ว่ากี่เปอร์เซ็นต์
- ใช้ได้ทั้ง macOS, Windows และ Linux (บน Windows พิมพ์ `python` แทน `python3`) ทดสอบทั้งสามระบบด้วยข้อมูลสมมติ ส่วนข้อมูลจริงทั้งปีลองบน macOS เท่านั้น

## License

[MIT](LICENSE) for this project's own files. Three files in `assets/` keep their own licences: GSAP
(`gsap.min.js`, unmodified, [GSAP standard licence](https://gsap.com/standard-license)), the Chonburi typeface by Cadson
Demak (`Chonburi-Regular.woff2`, [SIL Open Font License 1.1](assets/Chonburi-OFL.txt)) and Noto Sans Thai, cut down to
Thai and basic Latin (`NotoSansThai.woff2`, [SIL Open Font License 1.1](assets/NotoSansThai-OFL.txt)).
