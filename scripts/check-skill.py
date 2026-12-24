#!/usr/bin/env python3
"""Self-test: builds small fake homes, runs the real scripts on them and compares every number that once was wrong.

    python3 scripts/check-skill.py
"""
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.dont_write_bytecode = True
failures, passed = [], 0
try:
    FAR = ("Asia/Bangkok", "America/New_York")
    ZoneInfo(FAR[0])
except ZoneInfoNotFoundError:
    FAR = ()            # Windows without the tzdata package
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")


def check(name, got, want):
    global passed
    if got == want:
        passed += 1
    else:
        failures.append(f"{name}: got {got!r}, want {want!r}")


def write(home, path, rows):
    path = os.path.join(home, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(rows if isinstance(rows, str) else "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return path


def clean(**more):
    """This computer's environment without what points at real sessions. A value of None takes the name out."""
    return {k: v for k, v in {**os.environ, "CLAUDE_CONFIG_DIR": "", "CODEX_HOME": "", **more}.items() if v is not None}


def collect(home, tz="UTC", computer="UTC", jobs="2"):
    """computer: its own zone, as "ICT-7" for seven hours ahead, which Windows understands too."""
    run = subprocess.run([sys.executable, "-B", HERE + "/collect.py", "--year", "2026", "--tz", tz, "--home", home, "--jobs", jobs],
                         capture_output=True, encoding="utf-8", env=clean(TZ=computer))
    if run.returncode:
        raise SystemExit("collect.py failed:\n" + run.stderr[-2000:])
    with open(home + "/ai-wrap/2026/wrap.json", encoding="utf-8") as handle:
        return json.load(handle)


def render(home, *flags):
    return subprocess.run([sys.executable, "-B", HERE + "/render.py", home + "/ai-wrap/2026", *flags], capture_output=True, encoding="utf-8")


def at(day, clock):
    return f"2026-{day}T{clock}Z"


# ---- Claude records
def said(when, text, cwd="/way/alpha", **more):
    return {"parentUuid": None, "type": "user", "timestamp": when, "cwd": cwd, "message": {"role": "user", "content": text}, **more}


def reply(when, key, tokens, cwd="/way/alpha", blocks=(), model="claude-opus-5", first=False):
    row = {"timestamp": when, "cwd": cwd, "message": {"id": key, "model": model, "content": list(blocks),
           "usage": {"input_tokens": tokens, "output_tokens": 0}}}
    return {"type": "assistant", **row} if first else {"parentUuid": None, "type": "assistant", **row}


def queued(when, text, **more):
    note = {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": "human"}, "prompt": text, **more}
    return {"parentUuid": None, "type": "attachment", "timestamp": when, "attachment": note}


def bash(command, key="t1"):
    return {"type": "tool_use", "id": key, "name": "Bash", "input": {"command": command}}


# ---- Codex records
class Codex:
    def __init__(self, sid, cwd="/way/alpha", url="", start=None, **meta):
        self.rows, self.n, self.total = [], 0, 0
        meta.update(id=sid, cwd=cwd, git={"repository_url": url} if url else {})
        if start is not None:
            meta["subagent_history_start_ordinal"] = start
        self.add(meta.pop("when", at("03-01", "09:00:00")), "session_meta", meta)

    def add(self, when, kind, payload):
        self.rows.append({"timestamp": when, "ordinal": self.n, "type": kind, "payload": payload})
        self.n += 1
        return self

    def event(self, when, kind, **payload):
        return self.add(when, "event_msg", {"type": kind, **payload})

    def spend(self, when, tokens, total=None):
        self.total = self.total + tokens if total is None else total
        use = lambda v: {"input_tokens": v, "cached_input_tokens": 0, "output_tokens": 0, "total_tokens": v}
        return self.event(when, "token_count", info={"total_token_usage": use(self.total), "last_token_usage": use(tokens)})

    def item(self, when, **item):
        return self.event(when, "item_completed", item=item)

    def says(self, when, text):
        return self.item(when, type="UserMessage", content=[{"type": "text", "text": text}])


def epoch(when):
    import datetime as dt
    return int(dt.datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp())


def test_claude(home):
    base = ".claude/projects/-w-alpha/"
    write(home, base + "s1.jsonl", [
        said(at("05-01", "10:00:00"), "hello there"),
        reply(at("05-01", "10:01:00"), "m1", 600_000, blocks=[bash('echo "then; git commit"'), bash('cd /x && git -C /x commit -m "a"', "t9")]),
        reply(at("05-01", "10:01:00"), "m1", 600_000),                      # the same answer on a second line
        reply(at("05-01", "10:02:00"), "m2", 400_000, first=True),          # "type" as the first key
        reply(at("05-01", "10:02:00"), "m2", 400_000),
        said(at("05-01", "10:04:00"), "Continue where you left off."),
        said(at("05-01", "10:05:00"), "Continue where you left off. Then add tests"),
        said(at("05-01", "10:06:00"), "<task-notification>done</task-notification>"),
        reply(at("05-01", "10:07:00"), "m3", 10),
        queued(at("05-01", "10:06:30"), "also this"),                        # sent while Claude works: stored nowhere else
        queued(at("05-01", "10:06:40"), [{"type": "text", "text": "and that"}], origin=None),
        queued(at("05-01", "10:05:10"), "Continue where you left off. Then add tests"),      # already there as a message
        queued(at("05-01", "10:06:50"), "from an agent", isMeta=True),
        queued(at("05-01", "10:06:55"), "task done", commandMode="task-notification", origin={"kind": "task-notification"}),
        {"type": "last-prompt", "sessionId": "s1"},
        *[reply(at("05-02", "08:00:00"), "m9", 2_000_000)] * 3])            # a day written three times over, not twice
    copy = {"forkedFrom": {"sessionId": "s1"}}
    write(home, base + "s0-fork.jsonl", [                                    # a fork repeats its parent
        said(at("05-01", "10:00:00"), "hello there", cwd="/xen/beta", **copy),
        {**reply(at("05-01", "10:01:00"), "m1", 600_000, cwd="/xen/beta"), **copy},
        reply(at("05-01", "10:07:00"), "m3", 100)])                         # and holds a more complete count of m3
    logged = 600_000 * 2 + 400_000 * 2 + 110                                 # Claude's log counts lines, but not what a fork copied
    write(home, base + "s3.jsonl", [said(at("05-01", "10:00:30"), "run the nightly job", entrypoint="sdk-cli")])
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": [
        {"date": "2026-05-01", "tokensByModel": {"claude-opus-5": logged}},       # every transcript still there
        {"date": "2026-05-02", "tokensByModel": {"claude-opus-5": 6_000_000}},
        {"date": "2026-04-01", "tokensByModel": {"claude-opus-5": logged * 2}},   # transcripts deleted
        {"date": "2025-04-01", "tokensByModel": {"claude-opus-5": 5_000_000}}]}))
    write(home, ".gemini/antigravity-cli/history.jsonl", [{"timestamp": epoch(at("05-01", "10:03:00")) * 1000, "display": "to another tool", "conversationId": "g"}])
    w = collect(home)
    days = {d["d"]: d for d in w["days"]}
    check("one answer on several lines or files counts once, with its largest count", days["2026-05-01"]["claude"], 1_000_100)
    check("a day with all transcripts gets no estimate", (days["2026-05-01"]["est"], days["2026-05-02"]["est"]), (0, 0))
    check("a deleted day is the log divided by the measured double counting", days["2026-04-01"]["est"], round(logged * 2 / ((logged + 6_000_000) / 3_000_100)))
    check("a fork's copied message and machine messages are not the owner's, one sent while Claude works is", w["totals"]["prompts"], 4)
    check("a longer sentence that starts like the restart message is the owner's", w["talk"]["longest_chars"], len("Continue where you left off. Then add tests"))
    check("a session is one the owner wrote in, and a copied message belongs to the original",
          (w["totals"]["sessions"], {p["name"]: p["prompts"] for p in w["projects"] if p["prompts"]}), (1, {"way": 4}))
    check("only a git commit outside quotes is a commit", w["crew"]["counts"]["commits"], 1)
    check("other tools are named, not mixed in", (w["coverage"]["other_tools"], w["totals"]["prompts_by_tool"]), ({"antigravity": 1}, {"claude": 4, "codex": 0}))
    check("waiting for the owner is not agent time", w["totals"]["agent_hours"], round((120 + 60) / 3600, 4))
    return w


def test_codex(home):
    base = ".codex/sessions/2026/03/01/"
    resumed = Codex("a").event(at("03-01", "09:00:00"), "task_started", turn_id="1")
    resumed.says(at("03-01", "09:00:00"), "go").spend(at("03-01", "09:01:00"), 100).spend(at("03-01", "09:02:00"), 50)
    resumed.spend(at("03-01", "09:02:01"), 50, total=150)                    # the same report again
    resumed.event(at("03-01", "10:00:00"), "task_complete", turn_id="1", completed_at=epoch(at("03-01", "10:00:00")), duration_ms=3_600_000)
    resumed.event(at("03-01", "10:03:00"), "task_started", turn_id="2").spend(at("03-01", "10:03:00"), 30, total=30)      # a new process, a new total
    resumed.event(at("03-09", "10:00:00"), "task_complete", turn_id="2", started_at=epoch(at("03-01", "10:03:00")))      # closed days later, no duration
    resumed.item(at("03-09", "10:00:01"), type="Extension", kind="image_gen.generation", savedPath="/x.png")
    resumed.item(at("03-09", "10:00:02"), type="Extension", kind="web.search", action={"type": "search"})
    resumed.item(at("03-09", "10:00:03"), type="Extension", kind="web.search", action={"type": "openPage"})
    moved = write(home, base + "rollout-a.jsonl", resumed.rows)
    fork = Codex("b", start=3, thread_source="subagent").spend(at("03-01", "09:01:00"), 100).spend(at("03-01", "09:02:00"), 50)
    fork.spend(at("03-01", "09:05:00"), 7, total=157)
    write(home, base + "rollout-b.jsonl", fork.rows)
    guardian = Codex("c", start=99, thread_source="guardian_review").spend(at("03-01", "09:03:00"), 11).spend(at("03-01", "09:04:00"), 12)
    guardian.event(at("03-01", "09:04:30"), "token_count", info={"total_token_usage": {"total_tokens": 500}, "last_token_usage": {"total_tokens": 500}})
    stopped = Codex("g", start=99, thread_source="subagent").spend(at("03-01", "09:01:00"), 100)       # a copy and nothing else
    write(home, base + "rollout-g.jsonl", stopped.rows)
    write(home, base + "rollout-c.jsonl", guardian.rows)
    edge = Codex("d", when="2025-12-31T23:50:00Z").spend("2025-12-31T23:59:59Z", 1000).spend(at("01-01", "00:00:01"), 1000, total=1000)
    edge.spend(at("01-01", "00:00:02"), 60)
    write(home, ".codex/sessions/2025/12/31/rollout-d.jsonl", edge.rows)
    w = collect(home)
    check("Codex: resumed totals, forks, reviewers and New Year", w["totals"]["codex"], 180 + 7 + 23 + 60)
    check("a sum without detail is reported, not added", w["coverage"]["codex_reports_without_detail"], {"reports": 1, "tokens": 500})
    check("a recorded duration is used, a turn closed days later is not", w["records"]["longest_session"]["hours"], 1.0)
    check("a picture is not a web search", (w["crew"]["counts"]["web_searches"], w["crew"]["counts"]["images"]), (1, 1))
    os.makedirs(home + "/.codex/archived_sessions")
    os.rename(moved, home + "/.codex/archived_sessions/rollout-a.jsonl")
    check("an archived session is not counted twice", collect(home)["totals"]["codex"], 270)
    os.remove(home + "/.codex/archived_sessions/rollout-a.jsonl")
    w = collect(home)
    check("a deleted session is remembered", (w["totals"]["codex"], w["coverage"]["kept_after_deletion"]), (270, 1))
    for zone in FAR[:1]:
        check("also after another --tz", collect(home, zone)["totals"]["codex"], 180 + 7 + 23 + 1060)     # New Year comes earlier there
    w = collect(home)
    return w


def test_projects(home):
    base = ".codex/sessions/2026/06/01/"
    for i, (cwd, url, clock) in enumerate([
            ("/way/one", "https://github.com/team-a/api.git", "10:00:00"), ("/way/two", "git@github.com:team-b/api.git", "10:14:00"),
            ("/tmp/x", "https://github.com/me/solo", "11:00:00"), (home + "/.codex/worktrees/ab12/demo", "", "12:00:00")]):
        write(home, base + f"rollout-p{i}.jsonl", Codex(f"p{i}", cwd, url).says(at("06-01", clock), "work").rows)
    write(home, base + "rollout-q.jsonl", Codex("q", "/way/two", "git@github.com:team-b/api.git").says(at("06-01", "10:20:00"), "more").rows)
    w = collect(home)
    hands = {p["name"]: p["hands"] for p in w["projects"]}
    check("projects by owner, scratch clones and Codex worktrees", sorted(hands), ["demo", "solo", "team-a/api", "team-b/api"])
    check("time between two projects belongs to neither", (hands["team-a/api"], hands["team-b/api"], w["totals"]["switching_hours"]), (0, 0.1, round(14 / 60, 4)))


def test_paths():
    """The same questions a Windows computer asks, answered on any system."""
    spec = importlib.util.spec_from_file_location("collect", HERE + "/collect.py")
    code = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(code)
    for path, want in (("c:\\a\\b", "C:/a/b"), ("\\\\?\\C:\\a", "C:/a"), ("\\\\?\\UNC\\pc\\share\\a", "//pc/share/a"), ("\\\\pc\\share\\a", "//pc/share/a"), ("/a\\b", "/a\\b"), ("", "")):
        check(f"one spelling for {path}", code.tidy(path), want)
    for path, want in (("C:/me/a b", "file:///C:/me/a%20b"), ("//pc/share/me", "file:////pc/share/me"), ("/home/me/50%?", "file:///home/me/50%25%3F")):
        check(f"an address sqlite opens for {path}", code.address(path), want)
    windows, mac = code.Projects("C:\\Users\\Me", {}), code.Projects("/Users/me", {})
    for cwd, want in (("c:\\users\\me\\code\\Shop", "Shop"), ("C:\\Users\\Me", code.OUTSIDE), ("/c/Users/Me/code/shop", "Shop"), ("/d/work/game", "game"), ("/c/work/tool", "tool"),
                      ("C:\\Users\\Me\\onedrive-sync\\api", "onedrive-sync"), ("C:\\Users\\Me\\OneDrive\\notes", "notes"), ("C:\\Windows\\Temp\\x", code.SCRATCH)):
        check(f"on Windows, {cwd} is", windows.name(cwd)[0], want)
    for cwd, want in (("/Users/me/source/foo", "source"), ("/Users/me/onedrive-sync/api", "onedrive-sync"), ("/Users/me/tmp/x", "tmp"), ("/var/log/x", code.SCRATCH),
                      ("/tmpfiles/x", code.SCRATCH), ("/var/www/site", "site"), ("/srv/site2", "site2"), ("/d/work/game", "d")):
        check(f"elsewhere, {cwd} is", mac.name(cwd)[0], want)
    for command, want in (("\\ls -l", []), ("grep foo\\|\\bbar x", ["grep"]), ("C:\\x\\rg.exe a; ..\\go.cmd", ["rg", "go"])):
        check(f"programs in {command}", code.programs(command), want)


def test_windows(home):
    """What only a real Windows can show."""
    write(home, ".claude/projects/-w/s1.jsonl", [said(at("07-01", "12:00:00"), "at noon")])
    hour = lambda w: [h for day in w["heat"] for h, n in enumerate(day) if n]
    check("a time zone from MSYS2 does not move the clock", hour(collect(home, "", "Asia/Bangkok")), hour(collect(home, "", None)))
    deep = "\\\\?\\" + os.path.normpath(f"{home}/.claude/projects/{'x' * 150}/s2/subagents")
    os.makedirs(deep)
    with open(f"{deep}\\agent-{'y' * 100}.jsonl", "w", encoding="utf-8") as handle:
        handle.write(json.dumps(reply(at("07-01", "12:01:00"), "m1", 5)) + "\n")
    check("a file with a very long path counts", collect(home)["totals"]["claude"], 5)
    for n in range(70):
        write(home, f".claude/projects/-w/many{n}.jsonl", [said(at("07-02", f"12:{n // 60:02}:{n % 60:02}"), f"task {n}")])
    check("more sessions and processors than Windows can wait for at once", collect(home, jobs="100")["totals"]["sessions"], 71)
    shutil.rmtree("\\\\?\\" + os.path.normpath(home + "/.claude"))


def test_systems(home, others):
    """Paths as Windows, WSL and Linux write them, in a home that can be on any system."""
    me = "C:\\Users\\me\\"
    places = [(me + "source\\repos\\shop", "shop"), ("c:\\users\\me\\Source\\Repos\\shop\\api", "shop"), ("\\\\?\\D:\\work\\game", "game"),
              (me + "OneDrive - Team\\Documents\\notes", "notes"), ("\\\\wsl.localhost\\Ubuntu\\home\\me\\code\\tool", "tool"),
              ("/c/Users/me/code/shell", "shell"), ("/mnt/c/Users/me/code/linux", "linux"), ("/home/me/projects/server", "server"), ("/var/www/site", "site"),
              (me + "code\\web\\.claude\\worktrees\\calm-fox", "web"), (me + "AppData\\Local\\Temp\\x1", "งานชั่วคราว (temp)"), ("/tmp/x2", "งานชั่วคราว (temp)"),
              (me + "AppData\\Roaming\\orca\\chat-scratch\\x3", "งานชั่วคราว (temp)"), (me[:-1], "นอกโปรเจกต์"), (me + "Desktop", "นอกโปรเจกต์")]
    for i, (cwd, _) in enumerate(places):
        write(home, f".claude/projects/p{i}/s{i}.jsonl", [said(at("06-01", f"{i:02}:00:00"), "go", cwd=cwd)])
    write(home, ".claude/projects/p0/t.jsonl", [said(at("06-02", "10:00:00"), "run it", cwd=places[0][0]), reply(at("06-02", "10:01:00"), "m1", 5, cwd=places[0][0], blocks=[
        {"type": "tool_use", "id": "a", "name": "PowerShell", "input": {"command": "C:\\tools\\RG.exe TODO; .\\build.cmd"}}, bash("git status", "b"),
        {"type": "tool_use", "id": "c", "name": "Write", "input": {"file_path": me + "source\\repos\\shop\\v1.2\\Makefile"}}])])
    write(home, "ai-wrap/2026/aliases.json", "\ufeff" + json.dumps({"tool": "เครื่องมือ"}, ensure_ascii=False))      # as Notepad saves it
    write(home, ".codex/history.jsonl", [{"ts": epoch(at("01-02", "10:00:00")), "session_id": "old", "text": "สวัสดีตอนเช้า"}])
    places.append(("", "ไม่ทราบโปรเจกต์"))
    w = collect(home)
    check("Thai in the history log arrives whole", w["records"]["first_prompt"]["text"], "สวัสดีตอนเช้า")
    run = subprocess.run([sys.executable, "-B", HERE + "/collect.py", "--year", "2026", "--home", home, "--tz", "Nope/Nowhere"], capture_output=True, encoding="utf-8", env=clean())
    check("an unknown --tz says what to do", ("tzdata" in run.stderr, "Traceback" in run.stderr, run.returncode), (True, False, 1))
    want = {"เครื่องมือ" if name == "tool" else name for _, name in places}
    check("projects in folders of every system", {p["name"] for p in w["projects"]}, want)
    check("programs without their folder and ending", sorted(p[0] for p in w["crew"]["programs"]), ["RG", "build", "git"])
    for place, box in others.items():
        write(box, f"{place}/claude-profiles/p1/home/projects/-w/s1.jsonl", [said(at("06-04", "10:00:00"), "hello")])
        write(box, f"{place}/codex-runtime-home/home/sessions/rollout-a.jsonl", Codex("a").says(at("06-04", "11:00:00"), "hi").rows)
        orca(box, {"b": ("codex", ["t9"], [(at("06-03", "10:00:00"), "from a deleted chat")])}, place)
        check(f"Orca's sessions and journal in {place}", collect(box)["totals"]["prompts_by_tool"], {"claude": 1, "codex": 2})


def test_damage(home):
    """One bad record costs itself, not the year. A log that cannot be checked is reported, not dropped."""
    good = [said(at("07-01", "10:00:00"), "half an emoji \ud83d"), reply(at("07-01", "10:01:00"), "m1", 5, blocks=[bash("ls")])]
    lines = "".join(json.dumps(r) + "\n" for r in good)
    lines += "null\n" + json.dumps(said(at("07-01", "10:02:00"), ["just text"])) + "\n" + json.dumps(said("yesterday", "x")) + "\n{broken\n"
    write(home, ".claude/projects/-w/s1.jsonl", lines + json.dumps(said(at("07-01", "10:03:00"), "still here")) + "\n")
    write(home, ".codex/sessions/2026/07/01/rollout-e.jsonl", "null\n[]\n" + "".join(json.dumps(r) + "\n" for r in
          Codex("e", "/Volumes/SSD/shop").says(at("07-01", "11:00:00"), "go").spend(at("07-01", "11:01:00"), 7).rows))
    write(home, ".codex/sessions/2026/07/01/rollout-f.jsonl", Codex("f", "/mnt/disk/home/me/code/game").says(at("07-01", "12:00:00"), "go").rows)
    write(home, ".claude/history.jsonl", 'null\n{"timestamp": "soon", "display": "x"}\n')
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": [{"date": "2026-02-01", "tokensByModel": {"claude-opus-5": 7_200_000_000}}]}))
    w = collect(home)
    check("bad records are skipped and counted", (w["totals"]["prompts"], w["totals"]["tokens"], w["crew"]["counts"]["bad_lines"]), (4, 12, 6))
    check("a log nothing can check is reported", (w["totals"]["estimated"], w["coverage"]["claude_log_not_counted"]), (0, 7_200_000_000))
    check("a disk is not a project", {"shop", "game"} <= {p["name"] for p in w["projects"]}, True)
    if hasattr(os, "geteuid") and os.geteuid():         # root may read everything
        locked = os.path.dirname(write(home, ".claude/projects/-locked/s2.jsonl", [said(at("07-01", "13:00:00"), "behind a lock")]))
        os.chmod(locked, 0o400)
        check("a session that cannot be read is reported", collect(home)["coverage"]["unreadable"], 1)
        os.chmod(locked, 0o700)
        os.remove(locked + "/s2.jsonl")
    run = render(home)
    check("such a year renders", (run.returncode, run.stderr[-300:]), (0, ""))


def test_zone(home):
    """Claude's log counts by the days of the computer. A report for another zone must not take that for missing files."""
    million = 1_000_000
    rows = [reply(at(day, clock), key, million) for day, clock, key in (
        ("02-25", "11:30:00", "m1"), ("03-01", "17:30:00", "m2"), ("03-02", "05:00:00", "m3")) for _ in (1, 2)]
    write(home, ".claude/projects/-w/s1.jsonl", rows)
    log = [{"date": f"2026-{day}", "tokensByModel": {"claude-opus-5": n * million}} for day, n in (("02-25", 2), ("03-02", 4))]     # Thai days
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": log}))
    for zone in ("", "UTC", *FAR[1:]):
        t = collect(home, zone, "ICT-7")["totals"]
        check(f"nothing is missing, seen from {zone or 'home'}", (t["claude"], t["estimated"]), (3 * million, 0))
    log.append({"date": "2026-02-01", "tokensByModel": {"claude-opus-5": 6 * million}})        # deleted since
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": log}))
    for zone in ("", "UTC", *FAR[1:]):
        check(f"a deleted day is the same estimate, seen from {zone or 'home'}", collect(home, zone, "ICT-7")["totals"]["estimated"], 3 * million)
    write(home, ".claude/projects/-w/s0.jsonl", [reply("2025-12-31T20:00:00Z", "m0", 5_000_000)])        # 1 January there, 2025 in UTC
    log.append({"date": "2026-01-01", "tokensByModel": {"claude-opus-5": 5 * million}})
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": log}))
    check("a day at the edge whose file is here is not called missing", collect(home, "UTC", "ICT-7")["coverage"]["claude_log_not_counted"], 0)
    os.remove(home + "/.claude/projects/-w/s0.jsonl")
    os.remove(home + "/ai-wrap/2026/.cache.sqlite")
    log.pop()
    log.append({"date": "2026-01-01", "tokensByModel": {"claude-opus-5": 4 * million}})
    write(home, ".claude/stats-cache.json", json.dumps({"dailyModelTokens": log}))
    for zone, want in (("", (5 * million, 0)), ("UTC", (3 * million, 4 * million))):
        w = collect(home, zone, "ICT-7")
        check(f"a day that starts in another year, seen from {zone or 'home'}", (w["totals"]["estimated"], w["coverage"]["claude_log_not_counted"]), want)


def orca(home, sessions, place="Library/Application Support/orca"):
    """Orca's journal: {id: (provider, [native ids], [(time, words or None)])}"""
    os.makedirs(f"{home}/{place}", exist_ok=True)
    db = sqlite3.connect(f"{home}/{place}/agent-session-domain.db")
    db.execute("create table agent_session_records (session_id, record_json)")
    db.execute("create table journal_items (session_id, kind, message_role, prompt, payload_json)")
    for sid, (tool, native, items) in sessions.items():
        record = {"provider": tool, "providerHandleChain": [{"handle": {"sessionId": n}} for n in native], "location": {"workspaceId": "x::/w/alpha"}}
        db.execute("insert into agent_session_records values (?,?)", (sid, json.dumps(record)))
        for when, words in items:
            body = {"body": {"blocks": [{"type": "text", "text": words or ""}]}, "observedAt": epoch(when) * 1000}
            db.execute("insert into journal_items values (?,?,?,?,?)", (sid, "message" if words else "tool-call", "user" if words else "", words and 1, json.dumps(body)))
    db.commit()
    db.close()


ORCA = {"mac": "Library/Application Support/orca", "windows": "AppData/Roaming/orca", "linux": ".config/orca", "wsl": ".local/share/orca"}


def test_orca(home):
    write(home, ".claude/projects/-w/s1.jsonl", [said(at("06-04", "10:00:00"), "hello"), reply(at("06-04", "10:01:00"), "m1", 5)])
    orca(home, {"a": ("claude", ["s1"], [(at("06-04", "10:00:00"), "hello")]),                     # its transcript is here
                "b": ("codex", ["t9"], [(at("06-03", "10:00:00"), "from a deleted chat"), (at("06-03", "10:02:00"), None)]),
                "c": ("gemini", [], [(at("06-02", "10:00:00"), "to someone else")])})
    w = collect(home)
    check("Orca gives back chats that are gone, and other tools stay out of every number",
          (w["totals"]["prompts_by_tool"], w["totals"]["prompts"], w["totals"]["active_days"], w["records"]["streak"]["days"], w["coverage"]["orca_agent_hours"], w["coverage"]["other_tools"]),
          ({"claude": 1, "codex": 1}, 2, 2, 2, round(2 / 60, 4), {"gemini": 1}))


def test_fork(home, lonely, chain):
    """What a fork copied was done once, in the session it came from, or in the fullest copy when that one is gone."""
    def work(**more):
        return [{**row, **more} for row in (
            said(at("05-01", "10:00:00"), "start"), reply(at("05-01", "10:01:00"), "m1", 10, blocks=[bash("git commit -m x", "t1")]),
            reply(at("05-01", "10:04:00"), "m2", 10, blocks=[{"type": "tool_use", "id": "t2", "name": "WebSearch", "input": {}}]))]
    copy = work(forkedFrom={"sessionId": "s1"})
    new = [said(at("05-01", "12:00:00"), "go on"), reply(at("05-01", "12:02:00"), "m3", 10, blocks=[bash("ls", "t3")])]
    write(home, ".claude/projects/-w/s1.jsonl", work())
    write(home, ".claude/projects/-w/s2.jsonl", copy + new)
    write(lonely, ".claude/projects/-w/s2.jsonl", copy + new)
    write(lonely, ".claude/projects/-w/s3.jsonl", copy[:2] + [reply(at("05-01", "13:00:00"), "m4", 10)])
    for name, w, tokens in (("with its original", collect(home), 30), ("without it", collect(lonely), 40)):
        n, t = w["crew"]["counts"], w["totals"]
        check(f"a fork {name}", (n["tool_calls"], n["commands"], n["commits"], n["web_searches"], t["agent_hours"], t["prompts"], t["tokens"]),
              (3, 2, 1, 1, 0.1, 2, tokens))


    # s1 is gone but for a helper's file. s2, a fork of it, is gone too. s3 was forked from s2, s4 from s1.
    write(chain, ".claude/projects/-w/s1/subagents/agent-x.jsonl", [reply(at("05-01", "10:03:00"), "m9", 10)])
    first, more = work(), [said(at("05-01", "11:00:00"), "in the second"), reply(at("05-01", "11:01:00"), "m5", 10, blocks=[bash("ls", "t5")])]
    write(chain, ".claude/projects/-w/s3.jsonl", [{**row, "forkedFrom": {"sessionId": "s2"}} for row in first + more] + new)
    write(chain, ".claude/projects/-w/s4.jsonl", copy + [said(at("05-01", "14:00:00"), "<command-name>/model</command-name>"), said(at("05-01", "14:00:01"), "last")])
    line = lambda clock, text, sid="s1": {"timestamp": epoch(at("05-01", clock)) * 1000, "display": text, "sessionId": sid, "project": "/way/alpha"}
    write(chain, ".claude/history.jsonl", [line("10:00:05", "start, reworded"), line("10:02:00", "/clear"), line("10:30:00", "after the fork"), line("11:00:00", "in the second", "s2")])
    orca(chain, {"a": ("claude", ["s1"], [(at("05-01", "10:00:00"), "start"), (at("05-01", "10:04:00"), None)])})
    w = collect(chain)
    check("forks of forks, with the originals in other logs", (w["crew"]["counts"]["tool_calls"], w["totals"]["prompts"], w["totals"]["agent_hours"], w["totals"]["tokens"], w["crew"]["slash"]),
          (4, 5, round((4 + 1 + 2) / 60, 4), 50, [["/model", 1]]))


def test_short(home, apart, turns, bare):
    """A few minutes in one project are all of the time, not 0 hours and 140% of it."""
    write(home, ".claude/projects/-w/s1.jsonl", [said(at("05-01", "10:00:00"), "one", "/code/solo"), said(at("05-01", "10:08:24"), "two", "/code/solo")])
    write(apart, ".claude/projects/-w/s1.jsonl", [said(at("05-01", "10:00:00"), "one", "/code/solo"), said(at("05-01", "12:00:00"), "two", "/code/solo")])
    pages = []
    for place in (home, apart):
        collect(place)
        run = render(place)
        check("a short year renders", (run.returncode, run.stderr[-300:]), (0, ""))
        pages.append(page_data(place))
    check("a share is taken from seconds", (pages[0]["x"]["top_share"], pages[0]["totals"]["hands_hours"]), (1, 0.14))
    plain = lambda page, key: re.sub("[\x01\x02]", "", page["story"][key])
    check("less than an hour is told in minutes, and nothing of zero", [plain(pages[0], key) for key in ("projects", "projects_note", "duo", "duo_note")],
          ["อยู่กับ solo นานที่สุด 8 นาที", "คิดเป็น 100% ของเวลาที่นั่งคุยกับ AI", "คุยกับ Claude 8 นาที", ""])
    check("without measured time nobody is the longest", (pages[1]["x"]["measured_top"], "นานที่สุด" in pages[1]["story"]["projects"]), (False, False))
    check("nor is there an hour to compare, or a second project", (plain(pages[1], "duo"), plain(pages[1], "persona")), ("ส่งข้อความถึง Claude 2 ครั้ง", "ช่างทอมือใหม่"))
    check("no tokens, no sentence about them", (plain(pages[1], "tokens"), plain(pages[1], "crew")), ("", ""))
    for i, folder in enumerate(("/way/one/x", "/man/two/x") * 2):
        write(turns, f".claude/projects/-w/s{i}.jsonl", [said(at("05-01", f"10:{i * 5:02d}:00"), f"turn {i}", folder)])
    write(turns, ".codex/sessions/2026/05/01/rollout-t.jsonl", Codex("t", "/way/one/x").says(at("05-01", "11:16:00"), "you too").spend(at("05-01", "11:16:30"), 5).rows)
    collect(turns)
    render(turns)
    page = page_data(turns)
    check("time that went to switching is told as that", [plain(page, key) for key in ("projects_note", "duo", "duo_note")],
          ["เวลาทั้ง 15 นาทีเป็นช่วงสลับไปมาระหว่างโปรเจกต์", "ส่งข้อความถึง Claude 4 ครั้ง กับ Codex 1 ครั้ง", "มี 1 วันที่ใช้ทั้งคู่"])
    write(bare, ".codex/history.jsonl", [{"session_id": "x", "ts": epoch(at("05-01", clock)), "text": "all that is left"} for clock in ("09:00:00", "09:05:00")])
    collect(bare)
    check("a year of one line in a log renders", (render(bare).returncode, render(bare, "--share").returncode), (0, 0))
    story = page_data(bare)["story"]
    check("without a project nobody loves only one, and no night is told", (plain({"story": story}, "persona"), story["clock_note"]), ("ช่างทอมือใหม่", ""))
    check("the shared cloth knows the tools of a day", [d["used"] for d in page_data(bare, "share.html")["days"]], [2])


def test_days(home):
    """Midnight cuts a stretch, and a day counts for a tool by a message or a token."""
    write(home, ".claude/projects/-w/s1.jsonl", [
        said(at("04-30", "23:56:00"), "late"), *[reply(when, f"m{i}", 5) for i, when in enumerate((at("04-30", "23:59:00"), at("05-01", "00:03:00"), at("05-01", "00:05:00")))],
        said(at("05-01", "00:06:00"), "later")])
    write(home, ".codex/history.jsonl", [{"session_id": "gone", "ts": epoch(at("05-01", "09:00:00")), "text": "only the log kept this"},
                                         {"session_id": "gone", "ts": epoch(at("05-03", "09:00:00")), "text": "and this"}])
    w = collect(home)
    minutes = lambda rows, key: [round(row[key] * 60) for row in rows]
    check("time is split at midnight, by day and by month", [minutes(w[k], v)[:2] for k in ("days", "months") for v in ("hands", "agent")], [[4, 6], [4, 5]] * 2)
    check("a day counts for a tool by message or token", ([d["used"] for d in w["days"]], w["totals"]["days_by_tool"], w["totals"]["active_days"]),
          ([1, 3, 0, 2], {"claude": 1, "codex": 1, "both": 1}, 3))


def test_messages(home):
    """Messages without words, and what the history log adds to a transcript."""
    write(home, ".claude/projects/-w/s1.jsonl", [
        said(at("05-01", "10:00:00"), "hello"), said(at("05-01", "10:20:00"), [{"type": "image", "source": {}}]),
        said(at("05-01", "10:40:00"), '<pasted_content id="1">a long report</pasted_content id="1">'),
        said(at("05-01", "11:00:00"), "nightly job", promptSource="system"), said(at("05-01", "11:10:00"), [])])
    write(home, ".codex/sessions/2026/05/01/rollout-i.jsonl", Codex("i").says(at("05-01", "10:00:00"), "hi").item(
        at("05-01", "10:20:00"), type="UserMessage", content=[{"type": "local_image", "path": "/x.png"}]).rows)
    line = lambda clock, text, sid="s1": {"timestamp": epoch(at("05-01", clock)) * 1000, "display": text, "sessionId": sid, "project": "/way/alpha"}
    write(home, ".claude/history.jsonl", [line("10:00:00", "hello"), line("10:20:30", "hello as it was before an edit"), line("11:20:00", "nightly job"),
                                          line("12:00:00", "lost from the transcript"), line("12:30:00", "! ls"), line("12:40:00", "/clear"),
                                          line("13:00:00", "said once", "gone"), line("13:00:00", "said once", "gone"),
                                          line("14:00:00", "from the other folder"), {**line("15:00:00", "odd"), "sessionId": 5, "project": None}])
    write(home, ".claude/projects/-x/s1.jsonl", [said(at("05-01", "14:00:00"), "from the other folder")])        # one id, two files
    w = collect(home)
    check("a picture or a paste without words is a message without length", (w["totals"]["prompts"], w["totals"]["typed_prompts"], w["crew"]["counts"]["automated_prompts"]), (9, 6, 2))
    check("history adds only what a transcript lacks, once", (w["coverage"]["recovered"]["history_prompts"], w["totals"]["prompts_by_tool"]), (3, {"claude": 7, "codex": 2}))
    # a digest from before this was checked, of a session deleted since
    db = sqlite3.connect(home + "/ai-wrap/2026/.cache.sqlite")
    for path, stamp, body in db.execute("select path, stamp, body from digest where path like '%-w/s1.jsonl'").fetchall():
        old = {k: v for k, v in json.loads(body).items() if k not in ("heard", "forked")}
        db.execute("update digest set stamp=?, body=? where path=?", ("14:" + stamp.split(":", 1)[1], json.dumps(old), path))
    db.commit()
    db.close()
    os.remove(home + "/.claude/projects/-w/s1.jsonl")
    w = collect(home)
    check("an old digest still counts, and gets nothing from history", (w["totals"]["prompts"], w["coverage"]["kept_after_deletion"]), (8, 1))


def test_spelling(home):
    """An earlier version kept Windows files under their own spelling. They are the same files, not deleted ones."""
    path = write(home, ".claude/projects/-w/s1.jsonl", [said(at("08-01", "10:00:00"), "go"), reply(at("08-01", "10:03:00"), "m1", 5, blocks=[bash("git commit -m x")])])
    before = collect(home)
    db = sqlite3.connect(home + "/ai-wrap/2026/.cache.sqlite")
    body = db.execute("select body from digest").fetchone()[0]
    db.execute("delete from digest")
    db.executemany("insert into digest values (?,?,?)", [("C:\\u\\.claude\\projects\\-w\\s7.jsonl", "15:2026:UTC:1:1", body), ("C:/u/.claude/projects/-w/s7.jsonl", "16:2026:UTC:1:1", body)])
    db.commit()
    db.close()
    os.remove(path)
    after = collect(home)
    check("one file in two spellings is one session", (after["totals"]["agent_hours"], after["crew"]["counts"]["commits"], after["coverage"]["kept_after_deletion"]), (before["totals"]["agent_hours"], 1, 1))


def test_silent(home):
    """A year in which agents worked and the owner wrote nothing."""
    write(home, ".claude/projects/-w/s1.jsonl", [reply(at("08-01", "10:00:00"), "m1", 5), reply(at("08-01", "10:04:00"), "m2", 5)])
    w = collect(home)
    check("no message, no sitting", (w["totals"]["prompts"], w["records"]["longest_sitting"]), (0, None))
    check("both pages of a silent year render", (render(home).returncode, render(home, "--share").returncode), (0, 0))
    story = page_data(home)["story"]
    check("a silent year has no busiest hour", (story["clock"], story["talk"], "0" in story["hero"]), ("", "", False))


def page_data(home, name="index.html"):
    with open(home + "/ai-wrap/2026/" + name, encoding="utf-8") as handle:
        return json.loads(re.search(r'id="data">(.*?)</script>', handle.read(), re.S).group(1))


def test_page(home, single):
    for name, other in single.items():
        run = render(other)
        check(f"a year with {name} only renders", (run.returncode, run.stderr[-300:]), (0, ""))
    canary = "zebracorp"
    base = f"/way/{canary}-app"
    write(home, ".claude/projects/-w/s1.jsonl", [
        {"type": "ai-title", "aiTitle": canary + " title"},
        said(at("05-01", "10:00:00"), canary + " please", cwd=base), said(at("05-01", "10:05:00"), canary + " please", cwd=base),
        said(at("05-01", "10:05:10"), "รบกวนเเก้หน่อยนะ", cwd=base), said(at("05-01", "10:05:20"), "รบกวนเเก้หน่อยนะ", cwd=base),
        reply(at("05-01", "10:06:00"), "m1", 1000, cwd=base, model="claude-" + canary, blocks=[
            bash(canary + "-cli run"), {"type": "tool_use", "id": "t2", "name": canary + "Tool", "input": {}},
            {"type": "tool_use", "id": "t3", "name": f"mcp__{canary}__x", "input": {}},
            {"type": "tool_use", "id": "t4", "name": "Skill", "input": {"skill": canary}},
            {"type": "tool_use", "id": "t5", "name": "Write", "input": {"file_path": f"{base}/a.{canary}"}}])])
    write(home, ".codex/sessions/2026/05/01/rollout-z.jsonl", Codex("z", base, f"https://github.com/me/{canary}-app").says(at("05-01", "10:08:00"), canary).spend(at("05-01", "10:09:00"), 500).rows)
    wrap = json.dumps(collect(home), ensure_ascii=False)
    check("the fixture reaches every private field", wrap.count(canary) >= 9, True)
    check("both pages render", (render(home).returncode, render(home, "--share").returncode), (0, 0))
    check("time between the tools is told", re.sub("[\x01\x02]", "", page_data(home)["story"]["duo_note"]), "อีก 3 นาทีสลับไปมาระหว่างสองตัว และมี 1 วันที่ใช้ทั้งคู่")
    out = home + "/ai-wrap/2026/"
    with open(out + "share.html", encoding="utf-8") as handle:
        share = handle.read()
    check("nothing private in share.html", (canary in share, home in share, "claude_api_usd\":0" in share), (False, False, True))
    if os.name == "posix":       # Windows keeps a home folder to its owner by itself
        check("private pages are readable by the owner only", [oct(os.stat(out + f).st_mode & 0o777) for f in ("wrap.json", "index.html", "share.html", ".cache.sqlite")], ["0o600"] * 4)
    for story, good in (({"talk_note": "พิมพ์ไป 99 ครั้ง"}, False), ({"talk_note": "{totals.nope|int}"}, False), ({"wrong_key": "x"}, False),
                        ({"talk_note": "ปี 2026 พิมพ์ไป {totals.prompts|int} ข้อความ"}, True)):
        write(home, "ai-wrap/2026/story.json", json.dumps(story, ensure_ascii=False))
        check(f"story {story}", render(home).returncode == 0, good)
    for persona in ("ช่างประจำ {x.top.name}", "{records.first_prompt.text}", "สาย รบกวนแก้หน่อยนะ", "ช่างทอผ้า"):
        write(home, "ai-wrap/2026/story.json", json.dumps({"persona": persona}, ensure_ascii=False))
        render(home)
        check(f"the picture that hides names does not take over the persona {persona}", page_data(home)["story"]["card"], "คนรักเดียวใจเดียว")
    for card, good in (("ช่างทอ {totals.prompts|int} เส้น", True), ("{x.top.name}", True), ("{records.first_prompt.text}", False), ("{crew.skills.0.0}", False), (f"สาย {canary}-app", False)):
        write(home, "ai-wrap/2026/story.json", json.dumps({"card": card}, ensure_ascii=False))
        run = render(home)
        check(f"a line written for the picture, {card}", (run.returncode == 0, canary in page_data(home)["story"]["card"]), (good, False))
    with open(out + "index.html", encoding="utf-8") as handle:
        page = handle.read()
    write(home, "ai-wrap/2026/wrap.json", json.dumps({**json.loads(wrap), "schema": 14}))
    check("numbers from an older collect.py are refused", "run it again" in render(home).stderr, True)
    check("no placeholder left and no outside address loaded", (re.findall(r"__[A-Z]{3,}__", page), re.findall(r"(?:src|href)=[\"']?https?:", page)), ([], []))


def test_files():
    with open(SKILL + "/SKILL.md", encoding="utf-8") as handle:
        text = handle.read()
    head = re.match(r"---\nname: (\S+)\ndescription: (.+)\n---\n", text)
    check("SKILL.md front matter", (bool(head), head and head.group(1), head and len(head.group(2)) <= 1024), (True, "ai-wrap", True))
    for path in sorted(set(re.findall(r"`((?:scripts|references|assets|agents)/[\w./-]+)`", text))):
        check(f"SKILL.md names a real file {path}", os.path.exists(os.path.join(SKILL, path)), True)


with tempfile.TemporaryDirectory() as box:
    homes = {}
    for name in ("claude", "codex", "projects", "systems", *ORCA, "spelling", "only-windows", "damage", "zone", "fork", "lonely", "chain", "orca", "short", "apart", "turns", "bare", "days", "messages", "silent", "page"):
        homes[name] = os.path.realpath(box) + "/" + name
        os.makedirs(homes[name])
    test_claude(homes["claude"])
    test_codex(homes["codex"])
    test_projects(homes["projects"])
    test_systems(homes["systems"], {place: homes[name] for name, place in ORCA.items()})
    test_spelling(homes["spelling"])
    if os.name == "nt":
        test_windows(homes["only-windows"])
    test_damage(homes["damage"])
    test_zone(homes["zone"])
    test_fork(homes["fork"], homes["lonely"], homes["chain"])
    test_orca(homes["orca"])
    test_short(homes["short"], homes["apart"], homes["turns"], homes["bare"])
    test_days(homes["days"])
    test_messages(homes["messages"])
    test_silent(homes["silent"])
    test_page(homes["page"], {"Claude": homes["claude"], "Codex": homes["codex"]})
test_paths()
test_files()
for line in failures:
    print("FAIL", line)
if not FAR:
    print("SKIPPED the checks with a far --tz: no time zone data here. Get it with: python -m pip install tzdata")
print(f"{'FAIL' if failures else 'PASS'} {passed} checks passed, {len(failures)} failed")
sys.exit(bool(failures))
