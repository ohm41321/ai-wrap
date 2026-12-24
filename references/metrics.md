# What the numbers mean, and how they went wrong

Checked on one real year of heavy use in December 2026, with two reviews by Codex and two by an independent agent. Counts below
are from that year; they show how large a mistake was, not what to expect.

## Definitions

| Number | Meaning |
|---|---|
| Tokens | Input, cache reads, cache writes and output of every API response, once each |
| Hands-on time | Gaps between consecutive messages of the owner, 15 minutes at most. A gap counts for a project only when both messages are in it; the rest is `switching_hours`. The same rule splits Claude, Codex and `both`. A project's `share` is taken from seconds |
| Agent time | Codex: the recorded `duration_ms` of each turn. Claude, and Codex turns without a duration: stretches of records at most 5 minutes apart, cut at each message, so waiting for the owner is left out. Added over all agents; `clock_hours` counts overlapping agents once |
| Days and months | A stretch across midnight is cut there, so each day holds its own part and the days add up to the year |
| Days a tool was used | A message to it or a token from it is enough (`days[].used`: 1 Claude, 2 Codex, 3 both). Messages outlive token counts: by tokens alone, one day in ten with both tools was missed |
| Agents at once | How many of those stretches are open at the same moment |
| Prompts | Messages the owner sent, after removing those the app, a bot or another agent sent. A message with only an attachment counts, but not for the length |
| Sessions | Chats with at least one message from the owner. One that a script, a bot or the SDK started on its own is not counted, but its tokens and agent time are |
| Streak | Days in a row with a message from the owner |
| Projects | The git remote's repository name (with its owner when two owners share a name), else the first folder below the usual containers |
| Commands, files, commits | What was ordered in transcripts that still exist, not what succeeded |

## Traps: Claude

- One response is written on several lines with the same `message.id`, and forked sessions copy it into other files.
  Count each id once and keep the largest usage. Copied records carry `forkedFrom`; the original gets them. Before that,
  the order in which files were read decided it, and two runs could differ.
- `stats-cache.json` keeps daily totals after transcripts are deleted, but counts every line: about 1.94 times too much
  here, between 1.6 and 2.8 on single days. It does not count what a fork copied: on a day with complete files the log equals
  them to the token without the copies, and is tens of millions short of them with the copies. Estimate only `(log - what the files hold, counted the same way) / factor`. An
  earlier version compared the corrected log with the corrected files and topped up days that were complete.
- That log counts by the days of this computer. `--tz` changes only the days on the page: `raw` and the comparison keep
  the computer's days (`log_day()`). Comparing the log with days of another zone once added tens of millions of tokens to complete days.
  A log day that lies partly outside the year of another `--tz` has no times to split it by; what the files lack of it is
  reported in `claude_log_not_counted`. An estimate is shown on the day the log gives.
- A fork also repeats commands, files and time, not only tokens: 225 tool calls and 58 minutes in two files. Copied records
  go to `forked` by the session they came from, and count only when that session is gone, then once (`adopt()`). A fork of a
  fork names the second session but starts with the first one's records, so copies are matched by their first record. A
  session that a copy stands in for counts as present for Orca's journal and the history log. A helper's file
  (`<session>/subagents/`) carries the session's id but does not stand for it.
- `turn_duration` records are not working time: one said 800 minutes where records covered 16.
- `/clear` starts a new transcript in the same process, whose cost total goes on. Keep the largest per start time.
- Keys of a JSON line can come in any order; do not skip a line because `type` comes first.

- A message sent while Claude is working is an `attachment` record of type `queued_command`, not a `user` record: 57 of
  them here. Those from agents and finished tasks look the same but for `commandMode`, `origin` and `isMeta`. It is stored
  when Claude gets it and dated when it was sent, up to an hour earlier: its time must not reach back before its turn.
- A message can hold only a picture, or only `<pasted_content>` (21 here). It is the owner's, as `(attachment)`.
- With no day left that has all its transcripts, the double counting cannot be measured. The log is then reported as
  `claude_log_not_counted` and stays out of the totals; an earlier version dropped it without a word.

## Traps: Codex

- `threads.tokens_used` in `~/.codex/state_5.sqlite` is not a year's total. It holds the last running total, which
  restarts when an old session is resumed (7 sessions, a tenth of all Codex tokens lost), and starts at the parent's total in some
  reviewer files. Add up `last_token_usage` and skip an event whose total equals the one before.
- `subagent_history_start_ordinal` marks where a fork's own records begin; what comes before was copied. In 85 reviewer
  files the mark lies past the last record. Nothing in them was copied (914 events, none found elsewhere): count them. Only for reviewers; another fork with such a
  mark stopped before it did anything.
- A few reports give a total without input or output, more than half of them the first report of a reviewer. They are in `codex_reports_without_detail` and in no total.
- A turn without `duration_ms` can be closed days later. Its start and end once nearly tripled the agent hours.
- `Extension` items are web searches, pictures and timers. Look at `kind`.
- Codex moves old sessions to `archived_sessions`. A moved file is not a second one.
- Keep reading the running total before New Year, or the first report of January repeats December.

## Traps: the rest

- One record of an unknown shape used to end the whole run. It is now skipped and counted (`bad_lines`, printed when not
  zero). Half an emoji (a lone surrogate) is valid JSON but cannot be written: everything goes out through `dumps()`.
- `/Volumes/<disk>`, `/mnt/<x>` and `/media/<user>/<disk>` are not projects, nor is another person's home.
- `history.jsonl` repeats rows, and rewords messages of sessions that are still here (an edit, a link behind `$skill`, the
  question before an answer: 47 rows). For such a session add a row only when no message arrived within a minute of it and
  none has its words. That adds nothing to the real year; it is for transcripts with a gap.
- Keep hours at four decimals and round on the page. Rounding first once showed 0 hours and 140% for the same project, and
  hid a small error in agent time from the self-test.
- A digest in `.cache.sqlite` can be the only trace of a deleted session. A new `SCHEMA` must still read old digests.
- `share.html` is built from an allow-list (`public()` in `scripts/render.py`). Program names, file extensions and model
  names can carry a company's name. Add a field there only when the shared page shows it.
- The picture that hides names does not take over `persona` from `story.json`. A list of forbidden words was tried twice and
  leaked twice: it held the 14 most used skills of 52. Only a line written for strangers (`card`), or the default one made
  from public numbers, goes on it.
- A cloth needs two points per day or a day loses a colour: 365 days on a 633-point screen. It is woven larger and scaled.
- Codex history rows without a session file have no folder: "ไม่ทราบโปรเจกต์".
- Orca's journal keeps chats whose transcript is gone, with times but no tokens.

## Traps: other systems

- Windows reads and writes text files in an old code page unless told `encoding="utf-8"`. The log then counts as broken and
  is left out without a word, or the first Thai letter ends the run. Name the encoding in every `open()` and for both streams.
- One Windows folder has many spellings: `C:\x`, `c:\x`, `\\?\C:\x`, Git Bash's `/c/x`. `tidy()` and `Projects.root()` make
  them one. Its temp folder lies inside the home, and Documents can lie inside OneDrive. What holds for Windows only
  (`source\repos`, OneDrive) is applied to Windows paths only: on a Mac, `~/source` can be a project.
- MSYS2 sets `TZ=Asia/Bangkok` (Git Bash does not). Windows reads only the form `ICT-7` and takes the other for UTC with a
  summer time, so every hour and some days were wrong without a word. `own_clock()` removes such a name before the first time is converted.
- Windows finds no file whose path is longer than 260 characters unless it is opened in its long form: `native()`. GitHub's
  machines allow long paths, a computer at home mostly does not, so the workflow switches that off before it tests.
- `ZoneInfo` finds nothing on Windows without the `tzdata` package, not even UTC. Without `--tz` no zone data is needed.
- A Linux without a Thai typeface showed the whole page as boxes. Noto Sans Thai is embedded as the last choice, so a Mac or
  Windows keeps its own.
