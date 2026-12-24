#!/usr/bin/env python3
"""Draw the pictures in the README from a made-up year. Nothing here comes from a real session.

    uv run --with playwright python docs/demo.py        # needs Chrome
"""
import datetime as dt
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
PROJECTS = {"noodle-shop": 5, "cat-diary": 3, "rain-radar": 2, "tiny-synth": 2, "seed-swap": 1}
SAYINGS = ["ทำต่อเลย", "รันเทสต์ด้วย", "ทำไมปุ่มนี้กดไม่ได้", "ขอสั้นกว่านี้", "โอเค", "เพิ่มหน้าเมนู", "ลองใหม่อีกที", "สีนี้จืดไป", "commit ได้เลย"]
COMMANDS = ["npm test", "git status", "rg price src", "python3 build.py", "git commit -m 'step'", "ls", "node seed.js"]
HOURS = [3, 1, 0, 0, 0, 0, 0, 1, 3, 7, 9, 8, 4, 7, 9, 8, 7, 5, 3, 5, 8, 9, 8, 5]      # when this person works


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def claude(rng, t, cwd, turns, sid):
    for n in range(turns):
        yield {"parentUuid": None, "type": "user", "timestamp": stamp(t), "cwd": cwd, "sessionId": sid,
               "message": {"role": "user", "content": rng.choice(SAYINGS)}}
        for step in range(rng.randint(2, 7)):
            t += dt.timedelta(seconds=rng.randint(15, 110))
            tool = {"type": "tool_use", "id": f"{sid}-{n}-{step}", "name": "Bash", "input": {"command": rng.choice(COMMANDS)}}
            use = {"input_tokens": rng.randint(200, 4000), "cache_read_input_tokens": rng.randint(20_000, 150_000),
                   "cache_creation_input_tokens": rng.randint(1000, 9000), "output_tokens": rng.randint(200, 3000)}
            yield {"parentUuid": None, "type": "assistant", "timestamp": stamp(t), "cwd": cwd, "sessionId": sid, "message": {
                "id": f"m-{sid}-{n}-{step}", "model": rng.choice(["claude-opus-5", "claude-opus-5", "claude-sonnet-5"]), "content": [tool], "usage": use}}
        t += dt.timedelta(seconds=rng.randint(40, 700))


def codex(rng, t, cwd, turns, sid):
    rows, total = [("session_meta", {"id": sid, "cwd": cwd, "git": {}}, t), ("turn_context", {"model": "gpt-5.5", "cwd": cwd}, t)], 0
    for n in range(turns):
        said = {"type": "UserMessage", "content": [{"type": "text", "text": rng.choice(SAYINGS)}]}
        rows.append(("event_msg", {"type": "item_completed", "item": said}, t))
        for _ in range(rng.randint(2, 6)):
            t += dt.timedelta(seconds=rng.randint(20, 120))
            cached, fresh, out = rng.randint(20_000, 120_000), rng.randint(500, 9000), rng.randint(200, 2500)
            total += cached + fresh + out
            use = {"input_tokens": cached + fresh, "cached_input_tokens": cached, "output_tokens": out, "total_tokens": cached + fresh + out}
            rows.append(("event_msg", {"type": "token_count", "info": {"last_token_usage": use, "total_token_usage": {"total_tokens": total}}}, t))
        t += dt.timedelta(seconds=rng.randint(40, 700))
    for n, (kind, payload, when) in enumerate(rows):
        yield {"timestamp": stamp(when), "ordinal": n, "type": kind, "payload": payload}


def year(home):
    rng, day, count = random.Random(7), dt.datetime(2026, 1, 12), 0
    while day.month < 12 or day.day < 20:
        season = 0.35 + 0.5 * (day.timetuple().tm_yday / 365)
        for _ in range(rng.choice([1, 2, 2, 3, 4]) if rng.random() < season * (0.5 if day.weekday() > 4 else 1.15) else 0):
            count += 1
            start = day + dt.timedelta(hours=rng.choices(range(24), HOURS)[0], minutes=rng.randint(0, 59))
            cwd = "/work/" + rng.choices(list(PROJECTS), PROJECTS.values())[0]
            is_codex = rng.random() < (0.15 if day.month < 6 else 0.5)
            path = f"/.codex/sessions/rollout-{count}.jsonl" if is_codex else f"/.claude/projects/{cwd.replace('/', '-')}/{count}.jsonl"
            os.makedirs(os.path.dirname(home + path), exist_ok=True)
            with open(home + path, "w", encoding="utf-8") as handle:
                for row in (codex if is_codex else claude)(rng, start, cwd, rng.randint(3, 16), f"demo-{count}"):
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        day += dt.timedelta(days=1)


def shoot(page_file, out):
    """The two pictures of the README, and a look at the page on small screens. Returns what is wrong with it."""
    from playwright.sync_api import sync_playwright
    wrong = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        for width, height in ((1280, 800), (390, 844), (320, 568)):
            tab = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1.5, reduced_motion="reduce")
            tab.on("pageerror", lambda error: wrong.append(f"error on the page: {error}"))
            tab.goto(pathlib.Path(page_file).as_uri())
            tab.evaluate("document.fonts.ready")
            tab.wait_for_timeout(600)
            over = tab.evaluate("document.documentElement.scrollWidth - innerWidth")
            if over > 0:
                wrong.append(f"{over} px too wide on a screen of {width}")
            if width < 1280:
                tab.screenshot(path=f"{out}/phone-{width}.png", full_page=True)
                continue
            tab.screenshot(path=out + "/cloth.png")
            first, last = tab.locator("section").nth(0).bounding_box(), tab.locator("section").nth(1).bounding_box()
            tab.screenshot(path=out + "/sections.png", full_page=True, clip={
                "x": 0, "y": first["y"], "width": width, "height": last["y"] + last["height"] - first["y"]})
            tab.locator("#card").screenshot(path=out + "/card.png")
        browser.close()
    return wrong


if __name__ == "__main__":
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else HERE)
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory() as box:
        home = os.path.realpath(box)
        year(home)
        env = {**os.environ, "CLAUDE_CONFIG_DIR": "", "CODEX_HOME": "", "TZ": "UTC"}
        subprocess.run([sys.executable, "-B", SCRIPTS + "/collect.py", "--year", "2026", "--tz", "UTC", "--home", home], check=True, env=env)
        subprocess.run([sys.executable, "-B", SCRIPTS + "/render.py", home + "/ai-wrap/2026"], check=True)
        sys.exit("\n".join(shoot(home + "/ai-wrap/2026/index.html", out)) or None)
