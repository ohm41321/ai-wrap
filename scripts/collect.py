#!/usr/bin/env python3
"""Read every local Claude Code and Codex session of one year and write wrap.json.

Standard library only, read-only on the sources, no network. Definitions of every number: references/metrics.md.
"""
import argparse
import bisect
import collections
import datetime as dt
import functools
import glob
import hashlib
import json
import multiprocessing
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA = 16
GAP = 300          # an agent is "working" while its records are at most this many seconds apart
HANDS_GAP = 900    # the owner is "at it" while their prompts are at most this many seconds apart
TEXT_KEEP = 400    # characters of a prompt kept in the private cache

PAIR = ("claude", "codex")

Counter = collections.Counter


def epoch(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


# What a record with an unexpected shape raises. Such a record is skipped and counted, the year goes on.
BROKEN = (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError)


def tidy(path):
    """A path as this script compares them: with forward slashes, also one that Windows wrote."""
    if not re.match(r"[A-Za-z]:[\\/]|\\\\", path or ""):
        return path or ""
    path = path.replace("\\", "/")
    if path.startswith(("//?/", "//./")):       # the long form: //?/C:/x and //?/UNC/server/share
        path = re.sub(r"^UNC/", "//", path[4:])
    return path[:1].upper() + path[1:]


def native(path):
    """The path to open a file with. Windows finds nothing beyond 260 characters unless the path is in its long form."""
    if os.name != "nt":
        return path
    path = os.path.normpath(path)
    return "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path


def own_clock():
    """Git Bash on Windows sets TZ to a name such as Asia/Bangkok. Windows takes that for another time, without a word."""
    name = os.environ.get("TZ")
    if os.name == "nt" and name and not re.fullmatch(r"[A-Za-z]{3}(?:[+-]?\d{1,2}(?::\d\d){0,2}(?:[A-Za-z]{3})?)?", name):
        import ctypes               # here, because a small Linux may come without it
        del os.environ["TZ"]        # also for the processes this one starts
        ctypes.CDLL("ucrtbase")._tzset()


def dumps(value, **options):
    """JSON text that can always be written: half an emoji (a lone surrogate) becomes '?'."""
    return json.dumps(value, ensure_ascii=False, **options).encode("utf-8", "replace").decode()


@functools.lru_cache(maxsize=None)
def quarter(n):
    return dt.datetime.fromtimestamp(n * 900).strftime("%Y-%m-%d")


def log_day(t):
    """The day in this computer's own time zone, which is how Claude's daily log counts."""
    return quarter(int(t // 900))


def zone_of(name):
    """None is this computer's own zone, which needs no time zone data. Windows has none, and some small Linuxes."""
    if name.upper() == "UTC":
        return dt.timezone.utc
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, OSError, ValueError):
        raise SystemExit(f"--tz {name}: no such time zone here. If the name is right, get the data with: "
                         f"{os.path.basename(sys.executable)} -m pip install tzdata")


def bounds(year, zone):
    """The first second of a year and of the next one."""
    tz = zone_of(zone)
    return [dt.datetime(y, 1, 1, tzinfo=tz).timestamp() for y in (year, year + 1)]


def whole_days(lo, hi):
    """The same stretch of time, widened to whole days of this computer."""
    def midnight(t):
        return dt.datetime.combine(dt.datetime.fromtimestamp(t).date(), dt.time())
    return midnight(lo).timestamp(), (midnight(hi - 1) + dt.timedelta(days=1)).timestamp()


def hours(seconds):
    """Kept to a third of a second, so that parts still add up. Rounding is for the page."""
    return round(seconds / 3600, 4)


def spans(times, gap=GAP):
    """Merge sorted timestamps into [start, end] stretches without a pause longer than gap."""
    out = []
    for t in sorted(times):
        if out and t - out[-1][1] <= gap:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


def union(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def length(intervals):
    return sum(b - a for a, b in intervals)


def clip(a, b, lo, hi):
    """The part of one stretch inside the year, as a list of none or one."""
    a, b = max(a, lo), min(b, hi)
    return [[a, b]] if a <= b else []


# ---------------------------------------------------------------- prompt text

WRAPPERS = re.compile(
    r"<(system-reminder|ide_[a-z_]+|environment_context|user_instructions|INSTRUCTIONS|local-command-[a-z]+|"
    r"bash-(?:input|stdout|stderr)|in-app-browser-context)\b[^>]*>.*?</\1>", re.S)
PASTED = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content[^>]*>", re.S)
NOT_TYPED = ("<command-", "<task-notification", "<teammate-message", "<agent-message", "<subagent_notification",
             "<turn_aborted", "<user_shell", "Caveat:", "This session is being continued", "# AGENTS.md",
             "Base directory for this skill", "<skill>", "<bash-", "<local-command", "[Request interrupted",
             # sent by Orca, its bots, or another agent on the owner's machine
             "You are working inside Orca", "──── From:", "check your bus inbox")
RESUME = "Continue where you left off."   # Orca sends exactly this after a restart; a longer sentence is the owner's
ORCA_PREFIX = ("[Orca: your ", "[Your SOUL.md")
ATTACHED = ("image", "document", "file", "local_image", "local_file", "input_image", "input_file")
PLACEHOLDER = re.compile(r"\[(?:Image|Pasted text) #\d+[^\]]*\]")


def clean_prompt(text):
    """The words the owner typed, or '' when the record is machinery."""
    text = WRAPPERS.sub("", text or "")
    pasted, text = PASTED.search(text), PASTED.sub("", text).strip()
    if text.startswith(ORCA_PREFIX):
        # Orca puts its notes to a bot first, each between <<< and >>>; the owner's words come after the last one.
        text = text.rsplit(">>>", 1)[1].strip() if ">>>" in text else ""
        if "NO_REPLY" in text:
            return ""
    if text.startswith("<send_user_message_question_reply>"):
        return " / ".join(re.findall(r'"answer":\s*"((?:\\.|[^"\\])*)"', text)) or "(answer)"
    if text.startswith(NOT_TYPED) or text == RESUME:
        return ""
    return PLACEHOLDER.sub("", text).strip() or ("(attachment)" if text or pasted else "")


def words_of(content):
    """What the owner wrote in a message. A picture or a file sent without a word is a message too."""
    text = text_of(content)
    if not text.strip() and not isinstance(content, str) and any(b.get("type") in ATTACHED for b in content or []):
        return "(attachment)"
    return text


def fingerprint(text):
    """Enough to see that two records hold the same message."""
    return hashlib.sha1(normal(clean_prompt(text) or text)[:60].encode("utf-8", "replace")).hexdigest()[:12]


def slash_of(text):
    m = re.search(r"<command-name>\s*(/[\w:.-]+)", text) or re.match(r"\s*(/[a-z][\w:.-]*)(?=\s|$)", text)
    return m.group(1) if m else None


# ---------------------------------------------------------------- shell commands

NOISE = {"cd", "echo", "export", "set", "true", "then", "do", "done", "fi", "else", "if", "for", "while", "printf",
         "sleep", "test", "[", "[[", "exit", "source", ".", "local", "return", "wait", "unset", "eval", "esac",
         "case", "break", "continue", "{", "}", "(", ")", "function", "sudo", "env", "time", "command", "exec"}


def unquoted(command):
    """A shell command without its here-document bodies and quoted text."""
    command = re.sub(r"<<-?\s*(['\"]?)(\w+)\1.*?(?:\n\s*\2\b|\Z)", " ", command, flags=re.S)
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", " Q ", command, flags=re.S)


def programs(command):
    """Program names in an unquoted shell command."""
    found = []
    for part in re.split(r"&&|\|\||[;|\n&]|\$\(|`", command):
        for word in part.split():
            if re.match(r"^[A-Za-z_]\w*=", word) or word in NOISE:
                continue
            if re.match(r"(?:[A-Za-z]:|\.\.?)\\", word):        # any other backslash is the shell's, as in \ls
                word = word.replace("\\", "/")
            name = re.sub(r"\.(?:exe|cmd|bat)$", "", word.rsplit("/", 1)[-1], flags=re.I)
            if re.match(r"^[A-Za-z][\w.+-]{0,30}$", name) and name != "Q":
                found.append(name)
            break
    return found


COMMIT = re.compile(r"(?:^|[;&|(\n])\s*(?:\w+=\S*\s+)*git\b(?:\s+-[Cc]\s+\S+)*\s+commit\b")


def count_command(digest, command):
    digest["n"]["commands"] += 1
    command = unquoted(command)
    digest["programs"].update(set(programs(command)))
    if COMMIT.search(command):
        digest["n"]["commits"] += 1


# ---------------------------------------------------------------- one file

COUNTED = ("n", "tools", "programs", "skills", "mcp", "slash", "exts")


def part():
    """What was done: in a session, or in the piece of another session that a fork copied."""
    return {"spans": [], "prompts": [], "files": [], **{k: Counter() for k in COUNTED}}


def blank(tool, sid, sub):
    # heard: when every message arrived and its fingerprint, also of machine messages. None: read before this was kept.
    # forked: the copied pieces by the session they came from
    return {"tool": tool, "sid": sid, "sub": sub, "kind": "", "cwd": "", "repo": "", "title": "", "usage": [],
            "raw": Counter(), **part(), "effort": Counter(), "cost": None, "copied": 0, "heard": None, "forked": {}}


class Reader:
    """Collects the times, files and messages of one part while its records go by."""

    def __init__(self, into):
        self.into, self.times, self.stretches, self.files, self.queued, self.cwds = into, [], [], set(), [], Counter()

    def file(self, path):
        path = tidy(path)
        self.into["exts"][os.path.splitext(path)[1].lower() or "(none)"] += 1
        self.files.add(hashlib.sha1(path.encode("utf-8", "replace")).hexdigest()[:12])

    def close(self):
        d = self.into
        d["prompts"] += [q for q in self.queued if not any(abs(p[0] - q[0]) <= 120 and p[1] == q[1] for p in d["prompts"])]
        d["spans"], d["files"] = union(self.stretches + spans(self.times)), sorted(self.files)


FIRST_TYPE = re.compile(rb'\{\s*"type":\s*"([\w-]+)"')


def each_record(path, record, d):
    """Call record() on every line of a transcript. A line that is not what it should be costs only itself."""
    with open(native(path), "rb") as handle:
        for line in handle:
            try:
                record(line)
            except BROKEN:
                d["n"]["bad_lines"] += 1


def text_of(content):
    """The text of a message, which is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or "" for b in content or [] if b.get("type") == "text")


USAGE = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


def read_claude(path, lo, hi):
    sub = "/subagents/" in path
    sid = path.split("/subagents/")[0].rsplit("/", 1)[-1] if sub else os.path.basename(path)[:-6]
    d = blank("claude", sid, sub)
    d["heard"] = []
    usage, seen_tools, own, copies = {}, set(), Reader(d), {}
    wide = whole_days(lo, hi)

    def reader(o):
        """A fork starts with a copy of the records of the session it came from. That work was not done twice."""
        parent = (o.get("forkedFrom") or {}).get("sessionId")
        if not parent:
            return own
        d["copied"] += 1
        if parent not in copies:
            copies[parent] = Reader(d["forked"].setdefault(parent, part()))
        return copies[parent]

    def message_of_owner(o, t, text, into, box):
        """File one message under the owner, a slash command, or machinery."""
        d["heard"].append([t, fingerprint(text)])
        slash = slash_of(text)
        if slash:
            into["slash"][slash] += 1
        if (o.get("promptSource") == "system" or o.get("entrypoint") == "sdk-cli"
                or o.get("turnOrigin") in ("task_notification", "peer", "coordinator")):
            into["n"]["automated_prompts"] += 1
            return
        typed = clean_prompt(text)
        if typed:
            box.append([t, typed[:TEXT_KEEP], len(typed)])
        elif not slash:
            into["n"]["automated_prompts"] += 1

    def record(line):
        first = FIRST_TYPE.match(line)
        kind = first.group(1) if first else b""
        if first and kind not in (b"user", b"assistant", b"system", b"cost-state", b"ai-title", b"attachment"):
            return        # most lines are bookkeeping of the app
        o = json.loads(line)
        if kind == b"cost-state":
            d["cost"] = {"usd": o.get("totalCostUSD") or 0, "added": o.get("totalLinesAdded") or 0,
                         "removed": o.get("totalLinesRemoved") or 0, "start": (o.get("startTime") or 0) / 1000}
            return
        if kind == b"ai-title":
            d["title"] = o.get("aiTitle") or d["title"]
            return
        if o.get("type") not in ("user", "assistant", "system", "attachment") or not o.get("timestamp"):
            return
        t = epoch(o["timestamp"])
        message = o.get("message") or {}
        if o["type"] == "assistant" and wide[0] <= t < wide[1] and not o.get("forkedFrom"):
            u, model = message.get("usage") or {}, message.get("model") or "?"
            if u and model != "<synthetic>":
                # as Claude's own log counts: every line, by whole days of this computer, without what a fork copied
                d["raw"][log_day(t) + "|" + model] += sum(u.get(key) or 0 for key in USAGE)
        if not lo <= t < hi:
            return
        if o["type"] == "attachment":
            # A message the owner sent while Claude is working is stored here only, next to notices from agents and tasks.
            note = o.get("attachment") or {}
            if (note.get("type") == "queued_command" and note.get("commandMode") == "prompt" and not note.get("isMeta")
                    and (note.get("origin") or {}).get("kind", "human") == "human" and not sub and not o.get("isSidechain")):
                r = reader(o)
                # The turn goes on, so no new stretch. It is stored when Claude gets it but dated when it was sent, which
                # can be in the turn before; there it would only stretch over the wait between the two.
                if not r.times or t >= r.times[0]:
                    r.times.append(t)
                message_of_owner(o, t, words_of(note.get("prompt")), r.into, r.queued)
            return
        r = reader(o)
        n = r.into["n"]
        if o.get("cwd"):
            r.cwds[o["cwd"]] += 1
        if o["type"] == "system":
            if o.get("subtype") == "compact_boundary":
                n["compactions"] += 1
            return
        content = message.get("content")
        r.times.append(t)
        if o["type"] == "assistant":
            u = message.get("usage") or {}
            model = message.get("model") or "?"
            if model != "<synthetic>" and u:
                row = [t, model, *(u.get(key) or 0 for key in USAGE)]
                key = message.get("id") or o.get("uuid")
                if key not in usage or sum(row[2:]) > sum(usage[key][2:]):
                    usage[key] = row
            for block in content if isinstance(content, list) else ():
                if block.get("type") != "tool_use" or block.get("id") in seen_tools:
                    continue
                seen_tools.add(block.get("id"))
                name, arg = block.get("name") or "?", block.get("input") or {}
                n["tool_calls"] += 1
                if name.startswith("mcp__"):
                    r.into["mcp"][name.split("__")[1]] += 1
                    r.into["tools"]["MCP"] += 1
                    continue
                r.into["tools"][name] += 1
                if name in ("Bash", "PowerShell"):
                    count_command(r.into, str(arg.get("command") or ""))
                elif name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
                    r.file(str(arg.get("file_path") or arg.get("notebook_path") or ""))
                elif name == "Skill":
                    r.into["skills"][str(arg.get("skill") or "?")] += 1
                elif name in ("Agent", "Task"):
                    n["spawned"] += 1
                elif name == "WebSearch":
                    n["web_searches"] += 1
            return
        # user record
        if isinstance(content, list) and any(b.get("type") == "tool_result" for b in content):
            return
        # a message opens a new turn: the wait before it was not work
        r.stretches += spans(r.times[:-1])
        r.times = [t]
        text = words_of(content)
        if text.startswith("[Request interrupted"):
            n["interrupts"] += 1
        elif not (sub or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary")):
            message_of_owner(o, t, text, r.into, r.into["prompts"])

    each_record(path, record, d)
    for r in (own, *copies.values()):
        r.close()
        if r.cwds and not d["cwd"]:
            d["cwd"] = r.cwds.most_common(1)[0][0]
    d["usage"] = [[k] + v for k, v in usage.items()]
    return d


ORDINAL = re.compile(rb'"ordinal":\s*(\d+)')


def last_ordinal(path):
    with open(native(path), "rb") as handle:
        return max((int(m.group(1)) for m in (ORDINAL.search(line[:200]) for line in handle) if m), default=0)


def read_codex(path, lo, hi):
    d = blank("codex", "", False)
    d["heard"] = []
    r, previous, model, first_ordinal, meta = Reader(d), None, "?", 0, None
    turn = None      # turn: None before the first one, then whether one is running

    def record(line):
        nonlocal previous, model, first_ordinal, meta, turn
        head = line[:260]
        if (b'"reasoning"' in head or b"_output\"" in head or b'"world_state"' in head or b'"compacted"' in head):
            m = re.search(rb'"timestamp":\s*"([^"]+)"(?:,\s*"ordinal":\s*(\d+))?', head)
            if m and int(m.group(2) or 0) >= first_ordinal:
                t = epoch(m.group(1).decode())
                if lo <= t < hi and turn is not False:
                    r.times.append(t)
            return
        o = json.loads(line)
        p = o.get("payload") or {}
        if o.get("type") == "session_meta":
            if meta is None:
                meta = p
                d["sid"], d["cwd"] = p.get("id") or "", p.get("cwd") or ""
                d["repo"] = (p.get("git") or {}).get("repository_url") or ""
                source = p.get("thread_source")
                d["sub"] = bool(source in ("subagent", "guardian_review") or isinstance(p.get("source"), dict))
                d["kind"] = "guardian" if "guardian" in json.dumps([source, p.get("source")]) else ""
                # Records before this one were copied from the parent. Some reviewers put the mark past their own last
                # record; then nothing was copied and the whole file is their own work. Another fork with such a mark
                # stopped before it did anything itself.
                first_ordinal = p.get("subagent_history_start_ordinal") or 0
                if first_ordinal and d["kind"] == "guardian" and last_ordinal(path) < first_ordinal:
                    first_ordinal = 0
                auto = str(p.get("originator") or "")
                d["auto"] = auto == "codex_exec" or "agentd" in auto or "agent-bus" in auto
            return
        if o.get("type") == "turn_context":
            model = p.get("model") or model
            effort = p.get("effort") or ((p.get("collaboration_mode") or {}).get("settings") or {}).get("reasoning_effort")
            if effort and (o.get("ordinal") or 0) >= first_ordinal and o.get("timestamp") and lo <= epoch(o["timestamp"]) < hi:
                d["effort"][effort] += 1
            return
        if not o.get("timestamp") or (o.get("ordinal") or 0) < first_ordinal:
            return
        t = epoch(o["timestamp"])
        kind = p.get("type") if o.get("type") == "event_msg" else ""
        step = {}
        if kind == "token_count" and p.get("info"):
            total, last = p["info"].get("total_token_usage") or {}, p["info"].get("last_token_usage") or {}
            # The running total restarts when an old session is resumed and starts high in a fork,
            # so add up single responses. The same total twice is the same response reported again,
            # also when the first report came before New Year.
            step, previous = (last if total != previous else {}), total
        elif kind == "task_started":
            r.stretches += spans(r.times)
            r.times, turn = [], True
        elif kind in ("task_complete", "turn_aborted"):
            end = p.get("completed_at") or t
            # Only a recorded duration counts: start and end alone can be days apart (closed after a restart).
            r.stretches += clip(end - p["duration_ms"] / 1000, end, lo, hi) if p.get("duration_ms") else spans(r.times)
            r.times, turn = [], False
        if not lo <= t < hi:
            return
        if turn is not False:
            r.times.append(t)
        if not kind:
            return
        if step:
            cached, written = step.get("cached_input_tokens") or 0, step.get("cache_write_input_tokens") or 0
            row = [max(0, (step.get("input_tokens") or 0) - cached - written), cached, written, step.get("output_tokens") or 0]
            if any(row):
                d["usage"].append(["", t, model, *row])
            elif step.get("total_tokens"):      # a sum that says nothing about what it is made of is only reported
                d["n"]["bare_reports"] += 1
                d["n"]["bare_tokens"] += step["total_tokens"]
        if kind == "turn_aborted" and p.get("reason") == "interrupted":
            d["n"]["interrupts"] += 1
        elif kind == "item_completed":
            item = p.get("item") or {}
            what = item.get("type")
            if what == "UserMessage" and not d["sub"]:
                text = words_of(item.get("content"))
                typed = clean_prompt(text)
                d["heard"].append([t, fingerprint(text)])
                if d.get("auto") or not typed:
                    d["n"]["automated_prompts"] += 1
                else:
                    d["prompts"].append([t, typed[:TEXT_KEEP], len(typed)])
                    for name in re.findall(r"(?:^|\s)\$([a-z][\w:-]+)", typed):
                        d["skills"][name] += 1
            elif what == "CommandExecution":
                d["n"]["tool_calls"] += 1
                d["tools"]["Shell"] += 1
                command = item.get("command") or [""]
                count_command(d, str(command[-1] if isinstance(command, list) else command))
            elif what == "FileChange":
                d["n"]["tool_calls"] += 1
                d["tools"]["FileChange"] += 1
                for name, change in (item.get("changes") or {}).items():
                    r.file(name)
                    body = change.get("unified_diff") or ""
                    d["n"]["codex_added"] += len(re.findall(r"^\+(?!\+\+)", body, re.M))
                    d["n"]["codex_removed"] += len(re.findall(r"^-(?!--)", body, re.M))
                    if change.get("type") == "add":
                        d["n"]["codex_added"] += (change.get("content") or "").count("\n")
            elif what == "McpToolCall":
                d["n"]["tool_calls"] += 1
                d["tools"]["MCP"] += 1
                d["mcp"][item.get("server") or "?"] += 1
            elif what == "WebSearch" or item.get("kind") == "web.search":
                d["n"]["tool_calls"] += 1
                d["tools"]["WebSearch"] += 1
                d["n"]["web_searches"] += (item.get("action") or {}).get("type") == "search"
            elif what == "Extension":
                d["n"]["tool_calls"] += 1
                d["tools"][item.get("kind") or "Extension"] += 1
                d["n"]["images"] += item.get("kind") == "image_gen.generation" and bool(item.get("savedPath"))
            elif what == "CollabAgentToolCall" and "spawn" in str(item.get("tool")):
                d["n"]["spawned"] += 1
            elif what == "ContextCompaction":
                d["n"]["compactions"] += 1

    each_record(path, record, d)
    r.close()
    return d


def work(job):
    tool, path, lo, hi = job
    try:
        return path, (read_claude if tool == "claude" else read_codex)(path, lo, hi)
    except OSError as error:
        return path, {"error": str(error)}


# ---------------------------------------------------------------- sources

def address(path):
    """A file as sqlite wants it. With a share (//server/x) the server has to stay in the path."""
    return "file://" + ("" if path.startswith("/") else "/") + urllib.parse.quote(os.fsencode(path), safe="/:")


def open_ro(path):
    return sqlite3.connect(address(path) + "?mode=ro", uri=True)


# Where Orca keeps its data: macOS, Windows, Linux, and Linux inside Windows (WSL)
ORCA = ("Library/Application Support/orca", "AppData/Roaming/orca", ".config/orca", ".local/share/orca")


def real_unique(paths):
    out = []
    for p in paths:
        r = tidy(os.path.realpath(os.path.expanduser(p)))
        if os.path.isdir(r) and r not in out:
            out.append(r)
    return out


def find_homes(home):
    claude = [os.environ.get("CLAUDE_CONFIG_DIR") or "", home + "/.claude", home + "/.config/claude"]
    claude += [p for place in ORCA for p in glob.glob(glob.escape(f"{home}/{place}") + "/claude-profiles/*/home")]
    codex = [os.environ.get("CODEX_HOME") or "", home + "/.codex"]
    codex += [f"{home}/{place}/codex-runtime-home/home" for place in ORCA]
    return [p for p in claude if p], [p for p in codex if p]


def transcripts(root):
    """Every .jsonl below a folder, hidden ones left out."""
    for folder, below, names in os.walk(native(root), followlinks=True):
        below[:] = [name for name in below if name[0] != "."]
        yield from (tidy(os.path.join(folder, name)) for name in names if name.endswith(".jsonl") and name[0] != ".")


def session_files(home):
    claude, codex = find_homes(home)
    jobs = []
    for root in real_unique(p + "/projects" for p in claude):
        jobs += [("claude", f) for f in transcripts(root)]
    for root in real_unique([p + "/" + s for p in codex for s in ("sessions", "archived_sessions")]):
        jobs += [("codex", f) for f in transcripts(root)]
    return jobs


def read_history(home, lo, hi):
    """Prompt logs that outlive the transcripts: (tool, session, time, text, cwd), and prompts sent to other tools."""
    rows, others = [], Counter()
    claude, codex = find_homes(home)
    seen = set()
    for tool, name in [("claude", p + "/history.jsonl") for p in claude] + [("codex", p + "/history.jsonl") for p in codex] + \
                      [("antigravity", home + "/.gemini/antigravity-cli/history.jsonl")]:
        real = os.path.realpath(name)
        if real in seen or not os.path.isfile(real):
            continue
        seen.add(real)
        with open(real, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    o = json.loads(line)
                    if tool == "codex":
                        t, text, sid, cwd = float(o.get("ts") or 0), o.get("text"), o.get("session_id"), ""
                    else:
                        t, text = (o.get("timestamp") or 0) / 1000, o.get("display")
                        sid, cwd = o.get("sessionId") or o.get("conversationId"), o.get("project") or o.get("workspace") or ""
                except BROKEN:
                    continue
                if lo <= t < hi and text and isinstance(text, str):
                    if tool in PAIR:
                        rows.append((tool, str(sid or ""), t, text, str(cwd)))
                    else:
                        others[tool] += 1
    return rows, others


def read_orca(home, lo, hi):
    """Orca keeps its own journal of the chats it hosts, including chats whose transcript is gone."""
    path = next((p for p in (f"{home}/{place}/agent-session-domain.db" for place in ORCA) if os.path.isfile(p)), None)
    if not path:
        return {}
    out = {}
    try:
        db = open_ro(path)
        for sid, record in db.execute("select session_id, record_json from agent_session_records"):
            try:
                o = json.loads(record)
                native = {str((link.get("handle") or {}).get(k)) for link in o.get("providerHandleChain") or []
                          for k in ("sessionId", "threadId", "nativeId") if (link.get("handle") or {}).get(k)}
                place = tidy(str((o.get("location") or {}).get("workspaceId") or "").split("::")[-1])
            except BROKEN:
                continue
            out[sid] = {"tool": o.get("provider") or "?", "native": native, "cwd": place if re.match(r"/|[A-Z]:/", place) else "",
                        "times": [], "prompts": []}
        query = ("select session_id, kind, message_role, prompt, payload_json from journal_items "
                 "where kind in ('message','tool-call','diff')")
        for sid, kind, role, prompt, payload in db.execute(query):
            if sid not in out:
                continue
            m = re.search(r'"observedAt":\s*(\d+)', payload[-400:]) or re.search(r'"observedAt":\s*(\d+)', payload)
            t = int(m.group(1)) / 1000 if m else 0
            if not lo <= t < hi:
                continue
            out[sid]["times"].append(t)
            if kind == "message" and role == "user" and prompt:
                try:
                    typed = clean_prompt(text_of((json.loads(payload).get("body") or {}).get("blocks")))
                except BROKEN:
                    continue
                if typed:
                    out[sid]["prompts"].append([t, typed[:TEXT_KEEP], len(typed)])
        db.close()
    except sqlite3.Error as error:
        print("orca journal skipped:", error, file=sys.stderr)
        return {}
    return out


# ---------------------------------------------------------------- project names

CONTAINERS = {"code", "projects", "personal", "desktop", "documents", "downloads", "videos", "music", "src", "dev", "repos",
              "github", "work", "workspace", "workspaces", "orca", "movies", "pictures", "git", "sites", "developer"}
OUTSIDE = "นอกโปรเจกต์"      # home, Desktop, Downloads
UNKNOWN = "ไม่ทราบโปรเจกต์"   # the transcript is gone and the log kept no folder
SCRATCH, LOOSE = "งานชั่วคราว (temp)", "แชต Codex ทั่วไป"
NOT_PROJECTS = (OUTSIDE, UNKNOWN, SCRATCH, LOOSE)


class Projects:
    """Folder -> project. A repository's name wins, then the first folder below the usual containers."""

    def __init__(self, home, aliases):
        self.home = tidy(home).rstrip("/")
        self.aliases = {k.lower(): v for k, v in aliases.items()}
        self.repos, self.memo, self.shown, self.owners = {}, {}, {}, collections.defaultdict(set)

    def learn(self, cwd, url):
        if cwd and url:
            self.repos.setdefault(cwd, url)

    def survey(self, folders):
        """Look at every folder once before naming any, to know which repository names have several owners."""
        for cwd in folders:
            url = self.remote(self.root(cwd))
            if url:
                owner, name = self.owner_and_name(url)
                self.owners[name.lower()].add(owner.lower())

    @staticmethod
    def owner_and_name(url):
        parts = re.sub(r"\.git$", "", url.rstrip("/")).replace(":", "/").split("/")
        return (parts[-2] if len(parts) > 1 else ""), parts[-1]

    def repo_name(self, url):
        owner, name = self.owner_and_name(url)
        return f"{owner}/{name}" if len(self.owners[name.lower()]) > 1 else name

    # What comes before the folders a person made: a disk (also D:, a share, Git Bash's /c), then somebody's home
    MOUNT = re.compile(r"^(?:/Volumes/[^/]+|/mnt/[^/]+|(?:/run)?/media/[^/]+/[^/]+|//[^/]+/[^/]+|[A-Z]:|/[a-z](?=/Users/)|/var/www|/srv)?"
                       r"(?:/(?i:Users|home)/[^/]+)?(?=/|$)")
    TEMP = re.compile(r"/private/|/tmp|/var/(?!www(?:/|$))|/dev/shm(?:/|$)")
    WINDOWS = re.compile(r"[A-Z]:|//|/mnt/[a-z](?:/|$)")        # the last one is how WSL sees a disk of Windows
    WINDOWS_TEMP = re.compile(r"/(?:AppData/Local|Windows)/Temp(?:/|$)", re.I)       # the first one is inside the home
    ONEDRIVE = re.compile(r"OneDrive(?: - .+)?", re.I)          # where Windows can keep Documents and Desktop

    def root(self, cwd):
        """The folder a Claude worktree belongs to."""
        cwd = tidy(cwd)
        if self.home[1:2] == ":":       # Git Bash writes C:/x as /c/x
            cwd = re.sub(r"^/([a-z])(?=/|$)", lambda disk: disk.group(1).upper() + ":", cwd)
        return re.sub(r"/\.claude/worktrees/.*$", "", cwd)

    def remote(self, cwd):
        if cwd in self.repos:
            return self.repos[cwd]
        url = ""
        if os.path.isdir(cwd):
            try:
                url = subprocess.run(["git", "-C", cwd, "remote", "get-url", "origin"], capture_output=True,
                                     encoding="utf-8", errors="replace", timeout=5).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                pass
        self.repos[cwd] = url
        return url

    def name(self, cwd):
        if cwd not in self.memo:
            self.memo[cwd] = self.resolve(cwd)
        return self.memo[cwd]

    def resolve(self, cwd):
        label, space = self.guess(cwd)
        label = self.aliases.get(label.lower(), label)
        key = re.sub(r"[\s_-]+", "-", label.lower())
        return self.shown.setdefault(key, label), space

    def guess(self, cwd):
        cwd = self.root(cwd)
        if not cwd:
            return OUTSIDE, ""
        a, b = (cwd.lower(), self.home.lower()) if cwd[1:2] == ":" else (cwd, self.home)       # Windows ignores case
        inside_home = a == b or a.startswith(b + "/")
        inside = cwd[len(self.home):] if inside_home else self.MOUNT.sub("", cwd)
        windows = self.WINDOWS.match(cwd)
        if (not inside_home and self.TEMP.match(cwd)) or (windows and self.WINDOWS_TEMP.match(inside)) or "/orca/chat-scratch/" in cwd:
            url = self.remote(cwd)
            return (self.repo_name(url) if url else SCRATCH), ""
        parts = [p for p in inside.split("/") if p]
        if windows and parts and self.ONEDRIVE.fullmatch(parts[0]):
            parts.pop(0)
        space = ""
        if parts[:2] == ["orca", "workspaces"] and len(parts) > 2:
            space = parts[3] if len(parts) > 3 else ""
        if parts[:2] == [".orca", "bots"] and len(parts) > 2:
            return parts[2] + " bot", ""
        if parts[:2] in (["Documents", "ChatGPT"], ["Documents", "Codex"]) and len(parts) > 2:
            if parts[1] == "Codex":
                return LOOSE, ""
            return parts[2], ""
        url = self.remote(cwd)
        if url:
            return self.repo_name(url), space
        if parts[:2] == [".codex", "worktrees"]:
            parts = parts[3:]       # ~/.codex/worktrees/<id>/<repository>
        while parts and (parts[0].lower() in CONTAINERS or (windows and parts[0].lower() == "source")):
            parts.pop(0)
        return (parts[0] if parts else OUTSIDE), space


# ---------------------------------------------------------------- the year

def stats_cache(home):
    for root in real_unique(find_homes(home)[0]):
        try:
            with open(root + "/stats-cache.json", encoding="utf-8") as handle:
                log = json.load(handle)
            daily = [(dt.date.fromisoformat(r["date"]).isoformat(), {str(k): int(v) for k, v in r["tokensByModel"].items()}) for r in log["dailyModelTokens"]]
            return {"daily": daily, "split": {k: dict(v) for k, v in (log.get("modelUsage") or {}).items()}}
        except (OSError, *BROKEN):
            continue
    return {}


def peak(intervals):
    """Most intervals open at once, when, and the seconds spent at each number of open intervals."""
    marks = sorted([(a, 1) for a, b in intervals if b > a] + [(b, -1) for a, b in intervals if b > a])
    best, now, when, before, levels = 0, 0, 0, 0, Counter()
    for t, step in marks:
        if now:
            levels[now] += t - before
        now, before = now + step, t
        if now > best:
            best, when = now, t
    return best, when, levels


def top(counter, n):
    return [[k, v] for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))[:n]]


def normal(text):
    return re.sub(r"\s+", " ", text.replace("เเ", "แ")).strip().lower()


def build(year, home, zone, digests, history, orca, cache, aliases, others=None):
    tz = zone_of(zone)

    def local(t):
        return dt.datetime.fromtimestamp(t, tz)

    def day(t):
        return local(t).strftime("%Y-%m-%d")

    def by_day(a, b):
        """A stretch cut at midnight: (day, seconds) for each day it touches."""
        while True:
            night = dt.datetime.combine(local(a).date() + dt.timedelta(days=1), dt.time(), tzinfo=tz).timestamp()
            if not a < night < b:
                yield day(a), b - a
                return
            yield day(a), night - a
            a = night

    adopted = adopt(digests)
    others = Counter(others)
    projects = Projects(home, aliases)
    for d in digests:
        projects.learn(projects.root(d["cwd"]), d["repo"])
    projects.survey({d["cwd"] for d in digests} | {o["cwd"] for o in orca.values()} | {h[4] for h in history if h[4]})

    # -- tokens: one row per API response, whichever file repeats it, with its largest count
    seen, tokens = {}, []          # tokens: t, tool, model, fresh, cached, written, out, project, space
    raw = Counter()
    # what a fork copied belongs to the original, so originals come first
    digests.sort(key=lambda d: (d["sub"], d["copied"], d["spans"][0][0] if d["spans"] else 0))
    for d in digests:
        project, space = projects.name(d["cwd"])
        d["project"], d["space"] = project, space
        for key, value in d["raw"].items():
            raw[tuple(key.split("|", 1))] += value
        for key, t, model, fresh, cached, written, out in d["usage"]:
            entry = (t, d["tool"], model, fresh, cached, written, out, project, space)
            if key and key in seen:
                if sum(entry[3:7]) > sum(tokens[seen[key]][3:7]):
                    tokens[seen[key]] = entry[:7] + tokens[seen[key]][7:]
                continue
            if key:
                seen[key] = len(tokens)
            tokens.append(entry)

    # -- Claude days whose transcripts were deleted: Claude's own daily totals, less its double counting
    known = Counter()
    for row in tokens:
        if row[1] == "claude":
            known[log_day(row[0]), row[2]] += sum(row[3:7])
    # The log counts by the days of this computer. A report for another zone starts and ends inside such a day; the log
    # does not say at what time its tokens were used, so what the files lack of that day is left out and reported.
    lo, hi = bounds(year, zone)
    logged, edge = {}, 0
    for date, by_model in cache.get("daily") or ():
        start = dt.datetime.fromisoformat(date)
        a, b = start.timestamp(), (start + dt.timedelta(days=1)).timestamp()
        for model, value in by_model.items():
            if lo <= a and b <= hi:
                logged[date, model] = value
            elif a < hi and lo < b and value - raw.get((date, model), 0) > 0.001 * value:
                edge += value - raw.get((date, model), 0)
    same = [k for k, v in logged.items() if v > 1e6 and abs(raw.get(k, 0) - v) <= 0.01 * v and known.get(k)]
    factor = sum(logged[k] for k in same) / sum(known[k] for k in same) if same else None
    estimated = {}
    if factor:
        # only what the log has and the transcripts lack; both are counted the same double way
        estimated = {k: (v - raw.get(k, 0)) / factor for k, v in logged.items() if v - raw.get(k, 0) > 0.001 * v}
    error = calibration_error(same, logged, known)
    # with no day to measure the double counting on, the rest of the log is reported and stays out of the totals
    unchecked = edge + (0 if factor else sum(max(0, v - raw.get(k, 0)) for k, v in logged.items()))

    # -- sessions and prompts, from the best source that still has each session
    on_disk = {d["sid"] for d in digests if not d["sub"]} | set(adopted)
    prompts, copied = [], set()
    for d in digests:
        for t, text, size in () if d["sub"] else d["prompts"]:
            if (d["tool"], t, text) not in copied:      # a forked session repeats its parent's messages
                copied.add((d["tool"], t, text))
                prompts.append((t, d["tool"], d["project"], text, size, d["space"], d["sid"]))
    slash = Counter()
    for d in digests:
        slash.update(d["slash"])
    recovered = Counter()
    work_spans = [(d["spans"], d["tool"], d["project"], d["space"], d["sub"], d["sid"], d["title"]) for d in digests]
    covered, orca_agent = set(on_disk), 0
    for sid, o in orca.items():
        if o["native"] & on_disk or not o["times"]:
            continue
        if o["tool"] not in PAIR:
            others[o["tool"]] += len(o["prompts"])      # named, and in no number, as with the history of other tools
            continue
        project, space = projects.name(o["cwd"])
        covered |= o["native"]
        recovered["orca_sessions"] += 1
        worked = turns(o["times"], [p[0] for p in o["prompts"]])
        orca_agent += length(worked)
        work_spans.append((worked, o["tool"], project, space, False, sid, ""))
        prompts += [(p[0], o["tool"], project, p[1], p[2], space, sid) for p in o["prompts"]]
    taken = {(p[1], normal(p[3])[:60], int(p[0] // 120) + i) for p in prompts for i in (-1, 0, 1)}
    heard, unsure = {}, set()       # what arrived in each session, whichever files hold it
    for sid, d in [(d["sid"], d) for d in digests if not d["sub"]] + list(adopted.items()):
        there = heard.setdefault((d["tool"], sid), {"project": d["project"], "space": d["space"], "heard": []})
        if d["heard"] is None:
            unsure.add((d["tool"], sid))
        else:
            there["heard"] += d["heard"]
    for tool, sid, t, text, cwd in sorted(set(history)):        # the same row twice is one message
        there = heard.get((tool, sid))
        if (tool, sid) in unsure:
            continue
        if there:
            # Its transcript is here. Add only what it lacks: nothing arrived around that time, and nothing with these words.
            typed = clean_prompt(text)
            if (typed and not slash_of(text) and not text.startswith(("!", ">"))
                    and not any(abs(t - at) <= 60 or key == fingerprint(text) for at, key in there["heard"])):
                recovered["history_prompts"] += 1
                prompts.append((t, tool, there["project"], typed[:TEXT_KEEP], len(typed), there["space"], sid))
            continue
        if sid in covered:
            continue
        command = slash_of(text)
        if command and len(text) < 60:
            slash[command] += 1
            continue
        typed = clean_prompt(text)
        if not typed or (tool, normal(typed)[:60], int(t // 120)) in taken:
            continue
        project, space = projects.name(cwd) if cwd else (UNKNOWN, "")
        recovered["history_prompts"] += 1
        prompts.append((t, tool, project, typed[:TEXT_KEEP], len(typed), space, sid))
    prompts.sort()
    sessions = {(p[1], p[6]) for p in prompts}      # one that only a script or a bot started is not the owner's
    if not prompts and not tokens:
        raise SystemExit(f"No sessions found for {year}.")

    # -- the owner's own time: gaps between consecutive prompts. A gap belongs to a project (or a tool) only when both
    #    prompts do; the rest is time spent switching, which nobody can split.
    hands, hands_day, hands_tool, hands_month, hands_space = Counter(), Counter(), Counter(), Counter(), Counter()
    hands_total = switching = 0
    for before, after in zip(prompts, prompts[1:]):
        step = after[0] - before[0]
        if step > HANDS_GAP:
            continue
        tool = after[1] if after[1] == before[1] else "both"
        hands_total += step
        for date, piece in by_day(before[0], after[0]):
            hands_day[date] += piece
            if after[2] == before[2]:
                hands_month[date[:7], after[2]] += piece
        hands_tool[tool] += step
        if after[2] != before[2]:
            switching += step
            continue
        hands[after[2], tool] += step
        if after[5] == before[5]:
            hands_space[after[2], after[5]] += step
    stretch = spans([p[0] for p in prompts], HANDS_GAP)

    # -- agents' time
    agent, agent_day, per_project = Counter(), Counter(), collections.defaultdict(list)
    everyone, by_session = [], Counter()
    titles = {}
    for sp, tool, project, space, sub, sid, title in work_spans:
        for a, b in sp:
            agent[project, tool] += b - a
            for date, piece in by_day(a, b):
                agent_day[date] += piece
            everyone.append((a, b))
            per_project[project].append((a, b))
            by_session[tool, sid, project] += 0 if sub else b - a
        if title and not sub:
            titles[sid] = title
    clock = union(everyone)
    crowd, crowd_at, levels = peak(everyone)

    # -- days
    token_day, est_day = Counter(), Counter()
    month_tool, models, parts = Counter(), collections.defaultdict(Counter), collections.defaultdict(Counter)
    project_tokens, first_model = Counter(), {}
    for t, tool, model, fresh, cached, written, out, project, space in tokens:
        total = fresh + cached + written + out
        token_day[day(t), tool] += total
        month_tool[day(t)[:7], tool] += total
        project_tokens[project, tool] += total
        models[tool, model].update(tokens=total, out=out)
        first_model[tool, model] = min(first_model.get((tool, model), t), t)
        parts[tool].update(fresh=fresh, cached=cached, written=written, out=out)
    share = parts["claude"].copy()
    whole = sum(share.values()) or 1
    for (date, model), value in estimated.items():
        date = min(max(date, f"{year}-01-01"), f"{year}-12-31")     # a day of this computer, in the year of another zone
        token_day[date, "claude"] += value
        est_day[date] += value
        month_tool[date[:7], "claude"] += value
        models["claude", model]["tokens"] += value
        models["claude", model]["estimated"] += value
        logged_split = (cache.get("split") or {}).get(model) or {}
        split = {"fresh": logged_split.get("inputTokens") or 0, "cached": logged_split.get("cacheReadInputTokens") or 0,
                 "written": logged_split.get("cacheCreationInputTokens") or 0, "out": logged_split.get("outputTokens") or 0}
        base = sum(split.values())
        if not base:
            split, base = share, whole
        for k in split:
            parts["claude"][k] += value * split[k] / base
        models["claude", model]["out"] += value * split["out"] / base

    prompt_day, asked, heat = Counter(), Counter(), [[0] * 24 for _ in range(7)]
    for p in prompts:
        when = local(p[0])
        prompt_day[when.strftime("%Y-%m-%d")] += 1
        asked[when.strftime("%Y-%m-%d"), p[1]] += 1
        heat[when.weekday()][when.hour] += 1

    def used(date):
        """Which tools were used on a day, 1 Claude, 2 Codex, 3 both. A message or a token is enough: old messages
        outlive their token counts."""
        return sum(bit for bit, tool in enumerate(PAIR, 1) if token_day[date, tool] or asked[date, tool])

    active = sorted({k[0] for k in token_day} | set(prompt_day))
    active = [date for date in active if used(date)] or active
    days = []
    edges = [dt.date.fromisoformat(f({*active, *agent_day})) for f in (min, max)]     # work can run on past the last message
    cursor, last = edges
    streak = best_streak = 0
    streak_end = ""
    while cursor <= last:
        key = cursor.isoformat()
        streak = streak + 1 if key in prompt_day else 0
        if streak > best_streak:
            best_streak, streak_end = streak, key
        days.append({"d": key, "claude": round(token_day[key, "claude"]), "codex": round(token_day[key, "codex"]),
                     "est": round(est_day[key]), "prompts": prompt_day[key], "used": used(key),
                     "hands": hours(hands_day[key]), "agent": hours(agent_day[key])})
        cursor += dt.timedelta(days=1)

    # -- projects
    names = {p[2] for p in prompts} | {k[0] for k in agent} | {k[0] for k in project_tokens}
    rows = []
    for name in names:
        its = [p for p in prompts if p[2] == name]
        spaces = Counter({s: v for (n, s), v in hands_space.items() if n == name and s})
        rows.append({
            "name": name, "hands": hours(sum(hands[name, t] for t in PAIR + ("both",))),
            "share": round(sum(hands[name, t] for t in PAIR + ("both",)) / (hands_total or 1), 4),
            "split": {"hands": [hours(hands[name, t]) for t in PAIR + ("both",)], "agent": [hours(agent[name, t]) for t in PAIR],
                      "tokens": [project_tokens[name, t] for t in PAIR], "prompts": [sum(p[1] == t for p in its) for t in PAIR]},
            "agent": hours(sum(v for (n, _), v in agent.items() if n == name)),
            "clock": hours(length(union(per_project[name]))), "prompts": len(its),
            "tokens": round(sum(v for (n, _), v in project_tokens.items() if n == name)),
            "days": len({day(p[0]) for p in its}),
            "first": day(its[0][0]) if its else "", "last": day(its[-1][0]) if its else "",
            "spaces": [[k, hours(v)] for k, v in spaces.most_common(6)]})
    rows.sort(key=lambda r: (-r["hands"], -r["agent"], r["name"]))

    months = []
    for m in sorted({d["d"][:7] for d in days}):
        best = max(((v, p) for (mm, p), v in hands_month.items() if mm == m and v and p not in NOT_PROJECTS), default=(0, ""))
        inside = [d for d in days if d["d"].startswith(m)]
        months.append({"m": m, "claude": round(month_tool[m, "claude"]), "codex": round(month_tool[m, "codex"]),
                       "est": sum(d["est"] for d in inside), "prompts": sum(d["prompts"] for d in inside),
                       "hands": hours(sum(v for k, v in hands_day.items() if k.startswith(m))),
                       "agent": hours(sum(v for k, v in agent_day.items() if k.startswith(m))),
                       "top": best[1], "top_hands": hours(best[0])})

    # -- counts that only the transcripts hold
    n, programs_, tools, skills, mcp, exts, effort = (Counter() for _ in range(7))
    file_set, costs, costed = set(), {}, 0
    for d in digests:
        n.update(d["n"]); programs_.update(d["programs"]); skills.update(d["skills"]); mcp.update(d["mcp"])
        exts.update(d["exts"]); effort.update(d["effort"]); file_set.update(d["files"])
        for k, v in d["tools"].items():
            tools[{"Shell": "Bash", "FileChange": "Edit", "Write": "Edit", "Task": "Agent"}.get(k, k)] += v
        if d["cost"] and d["spans"]:
            # /clear starts a new transcript in the same process, whose running total goes on: keep the last total
            key = d["cost"]["start"] or d["sid"]
            costs[key] = max(costs.get(key, (0, 0, 0)), (d["cost"]["usd"], d["cost"]["added"], d["cost"]["removed"]))
            costed += 1
    usd, added, removed = (sum(c[i] for c in costs.values()) for i in range(3))

    # -- how the owner talks
    # long prompts are mostly pasted reports, so the words are counted in short ones only
    joined = [p[3] for p in prompts if p[4] <= 300 and not p[3].startswith("(a")]
    texts = [normal(t) for t in joined]
    typed_in = [p for p in prompts if p[3] not in ("(attachment)", "(answer)")]
    sizes = sorted(p[4] for p in typed_in)
    short = Counter(t for t in texts if 2 <= len(t) <= 40 and not t.startswith("/") and not re.fullmatch(r"[\d\W]+", t))
    words = {"thanks": r"ขอบคุณ|ขอบใจ|\bthanks?\b|\bthx\b", "continue": r"ทำต่อ|ไปต่อ|\bcontinue\b", "okay": r"โอเค|\bok(?:ay)?\b",
             "please": r"หน่อย|\bplease\b|\bpls\b", "why": r"ทำไม|\bwhy\b", "pretty": r"สวย|\bbeautiful\b", "ship": r"\bcommit\b|\bpush\b|\bdeploy\b",
             "laugh": r"555+|\blol\b", "wrong": r"ไม่ใช่|ผิด|\bwrong\b", "fix": r"แก้|\bfix\b", "slop": r"\bslop\b"}
    said = {k: sum(bool(re.search(v, t)) for t in texts) for k, v in words.items()}
    quirks = {"double_sara_e": sum("เเ" in t for t in joined), "has_sara_ae": sum("แ" in t or "เเ" in t for t in joined)}

    # -- records
    busiest = max(days, key=lambda d: d["claude"] + d["codex"])
    chatty = max(days, key=lambda d: d["prompts"])
    longest_sit = max(stretch, key=lambda s: s[1] - s[0]) if stretch else None
    night = [p for p in prompts if local(p[0]).hour < 6]
    latest = max(night, key=lambda p: (local(p[0]).hour, local(p[0]).minute), default=None)
    longest_session = max(by_session.items(), key=lambda kv: kv[1], default=((None, "", ""), 0))
    wake = {}
    for p in prompts:
        wake.setdefault(day(p[0]), local(p[0]))
    totals_tool = {t: round(sum(v for (_, tool), v in token_day.items() if tool == t)) for t in ("claude", "codex")}
    total = sum(totals_tool.values())
    est_total = round(sum(estimated.values()))
    which = Counter(d["used"] for d in days)
    disk = Counter()
    for d in digests:
        disk[d["tool"] + ("_sub" if d["sub"] else "")] += 1

    bare = n.pop("bare_reports", 0), n.pop("bare_tokens", 0)
    ordered = sorted(models.items(), key=lambda kv: -kv[1]["tokens"])
    return {
        "schema": SCHEMA,
        "meta": {"year": year, "timezone": zone or time.tzname[0], "generated": dt.datetime.now(tz).isoformat(timespec="minutes"),
                 "first": active[0], "last": active[-1], "gap_seconds": GAP, "hands_gap_seconds": HANDS_GAP},
        "totals": {"tokens": total, "claude": totals_tool["claude"], "codex": totals_tool["codex"], "estimated": est_total,
                   "parts": {t: {k: round(v) for k, v in parts[t].items()} for t in parts},
                   "prompts": len(prompts), "prompts_by_tool": {t: sum(p[1] == t for p in prompts) for t in PAIR},
                   "typed_prompts": len(typed_in),
                   "sessions": len(sessions), "sessions_by_tool": {t: sum(s[0] == t for s in sessions) for t in PAIR},
                   "hands_hours": hours(hands_total), "switching_hours": hours(switching),
                   "hands_by_tool": {k: hours(hands_tool[k]) for k in PAIR + ("both",)},
                   "days_by_tool": {"claude": which[1], "codex": which[2], "both": which[3]},
                   "crowd_hours": [hours(v) for v in (levels[1], levels[2], levels[3], sum(v for k, v in levels.items() if k > 3))],
                   "agent_hours": hours(sum(agent.values())), "clock_hours": hours(length(clock)),
                   "active_days": len(active), "span_days": len(days), "projects": len([r for r in rows if r["prompts"] and r["name"] not in NOT_PROJECTS])},
        "cost": {"claude_api_usd": round(usd, 2), "sessions_counted": costed},
        "months": months, "days": days, "heat": heat, "projects": rows,
        "models": [{"tool": k[0], "model": k[1], "tokens": round(v["tokens"]), "out": round(v["out"]),
                    "estimated": round(v["estimated"]), "first": day(first_model[k]) if k in first_model else ""} for k, v in ordered],
        "crew": {"counts": dict(n), "tools": top(tools, 14), "programs": top(programs_, 16), "skills": top(skills, 14),
                 "mcp": top(mcp, 10), "extensions": top(exts, 12), "effort": top(effort, 8), "slash": top(slash, 12),
                 "files_touched": len(file_set), "lines_added": added + n["codex_added"], "lines_removed": removed + n["codex_removed"]},
        "talk": {"phrases": top(Counter({k: v for k, v in short.items() if v > 1}), 14), "words": said, "quirks": quirks,
                 "counted_prompts": len(texts), "median_chars": sizes[len(sizes) // 2] if sizes else 0, "longest_chars": sizes[-1] if sizes else 0,
                 "one_liners": sum(s <= 20 for s in sizes), "night_prompts": len(night)},
        "records": {
            "busiest_day": {"d": busiest["d"], "tokens": busiest["claude"] + busiest["codex"], "estimated": busiest["est"] > 0},
            "chattiest_day": {"d": chatty["d"], "prompts": chatty["prompts"]},
            "streak": {"days": best_streak, "end": streak_end},
            "longest_sitting": {"hours": hours(longest_sit[1] - longest_sit[0]), "start": local(longest_sit[0]).isoformat(timespec="minutes"),
                                "end": local(longest_sit[1]).isoformat(timespec="minutes")} if longest_sit else None,
            "crowd": {"agents": crowd, "at": local(crowd_at).isoformat(timespec="minutes") if crowd else ""},
            "latest_prompt": {"at": local(latest[0]).isoformat(timespec="minutes"), "project": latest[2]} if latest else None,
            "longest_session": {"tool": longest_session[0][0], "project": longest_session[0][2], "hours": hours(longest_session[1]),
                                "title": titles.get(longest_session[0][1], "")},
            "first_prompt": {"at": local(prompts[0][0]).isoformat(timespec="minutes"), "tool": prompts[0][1], "text": prompts[0][3][:120]} if prompts else None},
        "coverage": {"files": dict(disk), "recovered": dict(recovered), "orca_agent_hours": hours(orca_agent), "claude_double_count": round(factor, 3) if factor else None,
                     "calibration_days": len({k[0] for k in same}), "estimate_error": error, "other_tools": dict(others or {}), "estimated_share": round(est_total / total, 4) if total else 0,
                     "claude_logged_without_correction": round(sum(logged.values())), "claude_log_not_counted": round(unchecked),
                     "codex_reports_without_detail": {"reports": bare[0], "tokens": bare[1]},
                     "claude_transcripts_complete_from": complete_from(known, logged, factor),
                     "transcript_only": "agent_hours, tools, commands, files, lines, skills, cost and tokens per project"},
    }


def adopt(digests):
    """What a fork copied was done in the session it came from. When that one is gone, the fullest copy stands in for it.

    A fork of a fork carries the first session along under the name of the second. All copies of one session start with
    the same record, so what starts alike is the same work and is counted once. Returns the sessions that were stood in for."""
    chats = [d for d in digests if not d["sub"]]
    here, starts, orphans = {d["sid"] for d in chats}, {d["spans"][0][0] for d in chats if d["spans"]}, collections.defaultdict(list)
    for d in chats:
        for parent, piece in d["forked"].items():
            if parent not in here and piece["spans"] and piece["spans"][0][0] not in starts:
                orphans[piece["spans"][0][0]].append((len(piece["prompts"]) + sum(piece["n"].values()), parent, d, piece))
    adopted = {}
    for copies in orphans.values():
        _, _, d, piece = max(copies, key=lambda c: c[0])
        adopted.update((parent, d) for _, parent, _, _ in copies)
        for key in COUNTED:
            d[key].update(piece[key])
        d["prompts"] = sorted(d["prompts"] + piece["prompts"])
        d["spans"], d["files"] = union(d["spans"] + piece["spans"]), sorted({*d["files"], *piece["files"]})
    return adopted


def calibration_error(same, logged, known):
    """How far the estimate lands from the truth on the days that can be checked, each guessed from the other days."""
    dates = {k[0] for k in same}
    missed = truth = 0
    for date in dates if len(dates) > 2 else ():
        rest, held = [k for k in same if k[0] != date], [k for k in same if k[0] == date]
        factor = sum(logged[k] for k in rest) / sum(known[k] for k in rest)
        real = sum(known[k] for k in held)
        missed += abs(sum(logged[k] for k in held) / factor - real)
        truth += real
    return round(missed / truth, 4) if truth else None


def turns(times, openings):
    """Working stretches of a chat, without the waits that end in a message from its owner."""
    out, marks, times = [], sorted(openings), sorted(times)
    for a, b in zip([0] + marks, marks + [float("inf")]):
        out += spans(times[bisect.bisect_left(times, a):bisect.bisect_left(times, b)])
    return union(out)


def complete_from(known, logged, factor):
    """First day after which every logged Claude day is fully covered by transcripts."""
    if not factor:
        return ""
    want, have = Counter(), Counter()
    for (d, _), v in logged.items():
        want[d] += v / factor
    for (d, _), v in known.items():
        have[d] += v
    short = [d for d in want if want[d] > 1e6 and have[d] < 0.9 * want[d]]
    after = [d for d in have if not short or d > max(short)]
    return min(after) if after else ""


def main():
    own_clock()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=dt.date.today().year)
    parser.add_argument("--home", default=os.path.expanduser("~"), help="home folder to read (tests use a fake one)")
    parser.add_argument("--out", help="output folder, default ~/ai-wrap/<year>")
    parser.add_argument("--tz", default="", help="IANA time zone, default this computer's")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")      # a pipe on Windows takes no Thai otherwise
    home = tidy(os.path.abspath(os.path.expanduser(args.home)))
    out = tidy(os.path.abspath(os.path.expanduser(args.out or f"{home}/ai-wrap/{args.year}")))
    os.makedirs(out, exist_ok=True)
    os.chmod(out, 0o700)
    lo, hi = bounds(args.year, args.tz)

    aliases = {}
    if os.path.isfile(out + "/aliases.json"):
        with open(out + "/aliases.json", encoding="utf-8-sig") as handle:       # Notepad may put a mark in front
            aliases = json.load(handle)

    started = time.time()
    store = out + "/.cache.sqlite"
    db = sqlite3.connect(store)
    os.chmod(store, 0o600)
    db.execute("create table if not exists digest (path text primary key, stamp text, body text)")
    for (path,) in db.execute("select path from digest").fetchall():
        if path != tidy(path):      # from a version that kept Windows' own spelling: the same file, not a deleted one
            db.execute("update or ignore digest set path = ? where path = ?", (tidy(path), path))
            db.execute("delete from digest where path = ?", (path,))
    kept = dict((p, (s, b)) for p, s, b in db.execute("select path, stamp, body from digest"))
    done, jobs, stamps, failed = {}, [], {}, []
    for tool, path in session_files(home):
        try:
            info = os.stat(native(path))
        except FileNotFoundError:
            continue
        except OSError as error:
            failed.append((path, str(error)))
            continue
        stamps[path] = f"{SCHEMA}:{args.year}:{args.tz}:{info.st_size}:{info.st_mtime_ns}"
        if kept.get(path, ("",))[0] == stamps[path]:
            done[path] = revive(json.loads(kept[path][1]))
        else:
            jobs.append((info.st_size, (tool, path, lo, hi)))
    jobs.sort(reverse=True, key=lambda j: j[0])
    print(f"{len(done)} sessions cached, reading {len(jobs)} ({sum(j[0] for j in jobs) / 1e9:.1f} GB)", file=sys.stderr)
    if jobs:
        with multiprocessing.Pool(min(args.jobs, len(jobs), 60)) as pool:       # Windows cannot wait for more than 63
            for path, digest in pool.imap_unordered(work, [j[1] for j in jobs]):
                if "error" in digest:
                    failed.append((path, digest["error"]))
                    continue
                db.execute("replace into digest values (?,?,?)", (path, stamps[path], dumps(digest)))
                done[path] = digest
    # A digest whose transcript has since been deleted stays, also one from an older version of this script: running
    # this now and then keeps the year. A Codex file that only moved (it archives them) is one session, not two.
    def identity(path):
        name = os.path.basename(path)
        return name if name.startswith("rollout-") else path
    here, gone = {identity(p) for p in stamps}, {}
    for p in sorted(kept, key=lambda p: len(kept[p][1])):
        if identity(p) not in here and kept[p][0].split(":")[1] == str(args.year):
            gone[identity(p)] = p       # the fullest digest wins
    done.update((p, within(revive(json.loads(kept[p][1])), lo, hi)) for p in gone.values())
    digests = [done[p] for p in sorted(done)]       # files arrive in any order; the result must not depend on it
    moved = sum(kept[p][0].split(":")[2] != args.tz for p in gone.values())
    if moved:
        print(f"{moved} deleted sessions were read with another --tz: hours next to New Year may be missing", file=sys.stderr)
    before = [p for p in gone.values() if int(kept[p][0].split(":")[0]) < 15 and (done[p]["copied"] or kept[p][0].split(":")[2])]
    if before:
        print(f"{len(before)} deleted sessions were read by an older version: work a fork copied, or days of another --tz, may "
              "count twice", file=sys.stderr)
    db.commit()
    db.close()

    history, others = read_history(home, lo, hi)
    wrap = build(args.year, home, args.tz, digests, history, read_orca(home, lo, hi), stats_cache(home), aliases, others)
    wrap["coverage"]["kept_after_deletion"] = len(gone)
    wrap["coverage"]["unreadable"] = len(failed)
    target = out + "/wrap.json"
    with open(target + ".tmp", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(dumps(wrap, indent=1))
    os.replace(target + ".tmp", target)
    os.chmod(target, 0o600)
    for path, error in failed:
        print("unreadable:", path, error, file=sys.stderr)
    skipped, unchecked = wrap["crew"]["counts"].get("bad_lines", 0), wrap["coverage"]["claude_log_not_counted"]
    if skipped:
        print(f"{skipped} records skipped: not valid, or of an unknown shape", file=sys.stderr)
    if unchecked:
        why = ("they lie on a day that is only partly inside the year of this --tz" if wrap["coverage"]["claude_double_count"] else
               "no day with all its transcripts is left to measure how often that log counts double")
        print(f"{unchecked / 1e9:.2f}B tokens in Claude's own log are NOT in the totals: {why}", file=sys.stderr)
    t = wrap["totals"]
    print(f"{target}\n{t['tokens'] / 1e9:.2f}B tokens (Claude {t['claude'] / 1e9:.2f}B, Codex {t['codex'] / 1e9:.2f}B, "
          f"{wrap['coverage']['estimated_share']:.0%} estimated), {t['prompts']:,} prompts, {t['sessions']} sessions, "
          f"{t['active_days']} days, {t['hands_hours']:.0f} h typing, {t['agent_hours']:.0f} agent-hours, {time.time() - started:.0f}s")


def within(d, lo, hi):
    """A digest cut to the year, for one that was read with the year of another time zone."""
    d["usage"] = [u for u in d["usage"] if lo <= u[1] < hi]
    for piece in (d, *d["forked"].values()):
        piece["prompts"] = [p for p in piece["prompts"] if lo <= p[0] < hi]
        piece["spans"] = [cut for a, b in piece["spans"] for cut in clip(a, b, lo, hi)]
    return d


def revive(d):
    d = {**blank(d["tool"], d["sid"], d["sub"]), **d}
    d["raw"], d["effort"] = Counter(d["raw"]), Counter(d["effort"])
    for piece in (d, *d["forked"].values()):
        for key in COUNTED:
            piece[key] = Counter(piece[key])
    return d


if __name__ == "__main__":
    main()
