#!/usr/bin/env python3
"""Turn wrap.json (and an optional story.json) into one self-contained page, index.html."""
import argparse
import base64
import datetime as dt
import json
import os
import pathlib
import re
import sys
import webbrowser

NEEDS = 15          # the first SCHEMA of collect.py with everything this page shows
HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")
MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
WEEKDAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]
NOT_PROJECTS = ("นอกโปรเจกต์", "ไม่ทราบโปรเจกต์", "งานชั่วคราว (temp)", "แชต Codex ทั่วไป")

# Every number in a sentence is a {path|format} filled from wrap.json, so a sentence cannot carry a wrong one.
STORY = {
    "hero": "{totals.prompts|int} ข้อความที่พิมพ์ถึง AI ทอเป็นผ้าผืนนี้",
    "projects": "อยู่กับ {x.top.name} นานที่สุด {x.top.hands|dur}",
    "projects_note": "คิดเป็น {x.top_share|pct} ของเวลาที่นั่งคุยกับ AI",
    "tokens": "ใช้ไปราว {totals.tokens|big} token แต่ AI คิดและเขียนเองแค่ {x.out|big}",
    "tokens_note": "{x.cached_share|pct} เป็นบทสนทนาเดิมที่อ่านซ้ำจาก cache",
    "clock": "ส่งข้อความบ่อยสุดตอน {x.top_hour} นาฬิกา",
    "clock_note": "ส่งหลังเที่ยงคืนถึงหกโมงเช้า {talk.night_prompts|int} ครั้ง",
    "calendar": "คุยกับ AI ติดกัน {records.streak.days|int} วัน",
    "calendar_note": "มีกิจกรรม {totals.active_days|int} วัน จาก {totals.span_days|int} วันนับแต่วันแรก",
    "duo": "คุยกับ Claude {totals.hands_by_tool.claude|dur} กับ Codex {totals.hands_by_tool.codex|dur}",
    "duo_note": "มี {totals.days_by_tool.both|int} วันที่ใช้ทั้งคู่",
    "talk": "ข้อความทั่วไปยาวแค่ {talk.median_chars|int} ตัวอักษร",
    "talk_note": "",
    "crew": "AI ทำงานพร้อมกันสูงสุด {records.crowd.agents|int} ตัว",
    "crew_note": "รวมเวลาทุกตัวได้ {totals.agent_hours|dur} เฉลี่ย {x.parallel|x} ตัวในช่วงที่มี AI ทำงาน",
    "persona": "", "persona_note": "",
    "card": "",         # the persona on the saved picture while names are hidden, written for strangers
}


def fitting(w):
    """Default sentences that depend on what the year holds."""
    t, story = w["totals"], {}
    if t["estimated"]:
        story["tokens_note"] = STORY["tokens_note"] + " ยอดนี้นับจากไฟล์จริง {x.measured|big} ที่เหลือเป็นค่าประมาณ"
    if t["switching_hours"]:
        story["projects_note"] = STORY["projects_note"] + " ส่วนอีก {totals.switching_hours|dur}เป็นช่วงสลับงานไปมา"
    if t["hands_by_tool"]["both"]:
        story["duo_note"] = "อีก {totals.hands_by_tool.both|dur}สลับไปมาระหว่างสองตัว และ" + STORY["duo_note"]
    if t["prompts"] and not w["x"]["measured_top"]:
        # no two messages in a row of one project were close enough, so nobody can be called the longest
        story.update(projects="คุยกับ AI ไป {totals.projects|int} โปรเจกต์" if t["projects"] else "คุยกับ AI เรื่องนอกโปรเจกต์",
                     projects_note="" if not t["projects"] else "เวลาทั้ง {totals.switching_hours|dur}เป็นช่วงสลับไปมาระหว่างโปรเจกต์" if t["switching_hours"]
                     else "ข้อความอยู่ห่างกันเกินไป จึงวัดเวลาไม่ได้")
    if not w["talk"]["night_prompts"]:
        story["clock_note"] = ""
    if not t["tokens"]:
        story.update(tokens="", tokens_note="")
    if not w["records"]["crowd"]["agents"]:
        story.update(crew="AI รันคำสั่งไป {crew.counts.commands|int} ครั้ง" if w["crew"]["counts"].get("commands") else "", crew_note="")
    if not t["prompts"]:
        story.update(hero="ผ้าผืนนี้ AI ทอเอง ไม่มีข้อความจากคุณ",
                     projects="AI ทำงานกับ {x.top.name} นานที่สุด {x.top.agent|dur}" if w["x"]["measured_top"] else "AI ทำงานเองทั้งปี",
                     projects_note="", clock="", clock_note="", calendar="AI ทำงาน {totals.active_days|int} วัน", calendar_note="", duo="AI ตัวไหนทำงานบ้าง", duo_note="", talk="")
    tools = [k for k in ("claude", "codex") if t["prompts_by_tool"].get(k)]
    if len(tools) == 1:
        name = tools[0].capitalize()
        story.update(duo=f"คุยกับ {name} {{totals.hands_by_tool.{tools[0]}|dur}}", duo_note="")
    if tools and not all(t["hands_by_tool"][k] for k in tools):       # no time to compare, so compare the messages
        story["duo"] = "ส่งข้อความถึง " + " กับ ".join(f"{k.capitalize()} {{totals.prompts_by_tool.{k}|int}} ครั้ง" for k in tools)
    story["persona"], story["persona_note"] = default_persona(w)
    return story


def big(v):
    for size, word in ((1e12, "ล้านล้าน"), (1e9, "พันล้าน"), (1e6, "ล้าน")):
        if v >= size:
            n = v / size
            return f"{n:.1f} {word}" if n < 100 else f"{n:,.0f} {word}"
    return f"{v:,.0f}"


def dur(v):
    """A length of time with its unit: nobody reads 0.14 hours."""
    if v < 59.5 / 60:
        return f"{v * 60:.0f} นาที" if v * 60 >= 0.5 or not v else "ไม่ถึงนาที"
    return f"{v:,.0f} ชั่วโมง" if v >= 9.95 else f"{v:.1f} ชั่วโมง"


def date(v):
    d = dt.date.fromisoformat(str(v)[:10])
    return f"{d.day} {MONTHS[d.month - 1]}"


FORMATS = {"big": big, "int": lambda v: f"{v:,.0f}", "dur": dur, "h": lambda v: f"{v:,.0f}" if v >= 9.95 else f"{v:.1f}", "pct": lambda v: f"{v * 100:.0f}%",
           "x": lambda v: f"{v:.1f}", "date": date, "time": lambda v: str(v)[11:16], "usd": lambda v: f"${v:,.0f}", "": str}


def derive(w):
    t = w["totals"]
    parts = [p for p in t["parts"].values()]
    whole = sum(sum(p.values()) for p in parts) or 1
    hours = [sum(row[h] for row in w["heat"]) for h in range(24)]
    named = [p for p in w["projects"] if p["name"] not in NOT_PROJECTS]
    measured_top = bool(named and named[0]["hands" if t["prompts"] else "agent"])
    named = named or w["projects"]
    evening = sum(hours[18:]) + sum(hours[:6])
    marks = w["talk"]["quirks"]
    return {"not_projects": NOT_PROJECTS, "measured": t["tokens"] - t["estimated"],
            "parallel": t["agent_hours"] / (t["clock_hours"] or 1), "top": named[0], "second": named[1] if len(named) > 1 else named[0], "top_share": named[0]["share"], "measured_top": measured_top,
            "cached_share": sum(p.get("cached", 0) for p in parts) / whole, "out": sum(p.get("out", 0) for p in parts),
            "top_hour": max(range(24), key=hours.__getitem__), "evening_share": evening / (sum(hours) or 1),
            "top_weekday": WEEKDAYS[max(range(7), key=lambda d: sum(w["heat"][d]))],
            "hours_per_day": t["hands_hours"] / (t["active_days"] or 1),
            "double_share": marks["double_sara_e"] / (marks["has_sara_ae"] or 1), "hours": hours}


def default_persona(w):
    x, talk = w["x"], w["talk"]
    if not w["totals"]["prompts"]:
        return "โรงทอเดินเอง", "AI ทำงานไป {totals.agent_hours|dur}โดยไม่มีข้อความจากคุณ"
    if w["records"]["crowd"]["agents"] >= 8:
        brief = " แล้วสั่งงานด้วยข้อความราว {talk.median_chars|int} ตัวอักษร" if talk["median_chars"] <= 60 else ""
        return "ผู้กำกับกองถ่าย AI", "เคยปล่อย AI ทำงานพร้อมกัน {records.crowd.agents|int} ตัว" + brief
    if talk["night_prompts"] > 0.15 * w["totals"]["prompts"]:
        return "ช่างทอกะดึก", "ส่งข้อความหลังเที่ยงคืน {talk.night_prompts|int} ครั้ง"
    if x["measured_top"] and x["top_share"] > 0.5:
        return "คนรักเดียวใจเดียว", "เวลา {x.top_share|pct} อยู่กับ {x.top.name}"
    if w["totals"]["projects"] > 1:
        return "นักลองสารพัดช่าง", "ทำไป {totals.projects|int} โปรเจกต์ในปีเดียว"
    return "ช่างทอมือใหม่", "ส่งข้อความถึง AI {totals.prompts|int} ครั้ง"


def fill(text, data):
    def one(m):
        path, _, form = m.group(1).partition("|")
        value = data
        for step in path.split("."):
            value = value[int(step)] if isinstance(value, list) else value[step]
        return "\x01" + FORMATS[form](value) + "\x02"
    return re.sub(r"\{([^{}]+)\}", one, text)


def write_story(w, custom):
    unknown = sorted(set(custom) - set(STORY))
    if unknown:
        raise SystemExit(f"story.json has unknown keys: {', '.join(unknown)}. Known: {', '.join(STORY)}")
    story = dict(STORY)
    story.update(fitting(w))
    story.update(custom)
    year = str(w["meta"]["year"])
    for key, text in story.items():
        bare = re.sub(r"\{[^{}]*\}", "", text).replace(year, "")
        if re.search(r"[0-9๐-๙]", bare):
            raise SystemExit(f"story.json: '{key}' has a typed-in number. Use a {{path|format}} from wrap.json: {text}")
        try:
            story[key] = fill(text, w)
        except (KeyError, IndexError, ValueError, TypeError) as error:
            raise SystemExit(f"story.json: '{key}' points to something wrap.json does not have: {error!r} in {text}")
    return story


KNOWN_MODEL = re.compile(r"(claude-)?(opus|sonnet|haiku|fable)(-\d+)+|gpt-\d+(\.\d+)?(-(sol|luna|astra|codex|mini|nano|max|pro))*")


def pick(source, *keys):
    return {k: source[k] for k in keys if k in source}


def public(w):
    """What a stranger may see, built up from nothing: a field not named here never reaches share.html."""
    letters = {}
    for p in w["projects"]:
        i = len(letters) - sum(n in letters for n in NOT_PROJECTS)
        letters[p["name"]] = p["name"] if p["name"] in NOT_PROJECTS else f"โปรเจกต์ {chr(65 + i % 26)}{i // 26 or ''}"
    models = {}
    for m in w["models"]:
        name = m["model"] if KNOWN_MODEL.fullmatch(m["model"]) else "โมเดลอื่น"
        row = models.setdefault((m["tool"], name), {"tool": m["tool"], "model": name, "tokens": 0, "estimated": 0})
        row["tokens"] += m["tokens"]
        row["estimated"] += m["estimated"]
    r, c = w["records"], w["coverage"]
    return {
        "meta": pick(w["meta"], "year", "first", "last"),
        "totals": pick(w["totals"], "tokens", "claude", "codex", "estimated", "parts", "prompts", "prompts_by_tool", "sessions",
                       "sessions_by_tool", "hands_hours", "switching_hours", "hands_by_tool", "days_by_tool", "crowd_hours",
                       "agent_hours", "clock_hours", "active_days", "span_days", "projects"),
        "cost": {"claude_api_usd": 0},
        "months": [dict(pick(m, "m", "claude", "codex", "est", "prompts", "top_hands"), top=letters.get(m["top"], "")) for m in w["months"]],
        "days": [pick(d, "d", "claude", "codex", "est", "prompts", "used") for d in w["days"]],
        "heat": w["heat"],
        "projects": [dict(pick(p, "hands", "share", "split", "agent", "prompts", "tokens", "days"), name=letters[p["name"]], spaces=[],
                          first="", last="") for p in w["projects"]],
        "models": sorted(models.values(), key=lambda m: -m["tokens"]),
        "crew": {"counts": pick(w["crew"]["counts"], "commands", "commits", "web_searches", "images", "spawned", "interrupts", "compactions"),
                 "programs": [], **pick(w["crew"], "files_touched", "lines_added")},
        "talk": {"phrases": [], "quirks": {"double_sara_e": 0, "has_sara_ae": 0}, **pick(w["talk"], "median_chars", "night_prompts")},
        "records": {**pick(r, "busiest_day", "chattiest_day", "streak", "longest_sitting", "crowd"),
                    "latest_prompt": pick(r["latest_prompt"], "at") if r.get("latest_prompt") else None,
                    "longest_session": {"hours": r["longest_session"]["hours"], "project": letters.get(r["longest_session"]["project"], "")},
                    "first_prompt": None},
        "coverage": {"files": c["files"], "recovered": c["recovered"], "other_tools": {},
                     **pick(c, "claude_double_count", "calibration_days", "estimate_error", "estimated_share", "orca_agent_hours", "claude_log_not_counted",
                                  "codex_reports_without_detail")},
    }


def card_persona(w, custom):
    """The line on the picture while names are hidden. It is made of public numbers unless the owner wrote one for
    strangers (`card`), which is filled from public numbers too. The persona on the private page is never taken over:
    no list of forbidden words can tell what a sentence gives away."""
    shown = public(w)
    shown["x"] = derive(shown)
    text = custom.get("card") or default_persona(shown)[0]
    try:
        text = fill(text, shown)
    except (KeyError, IndexError, ValueError, TypeError) as error:
        raise SystemExit(f"story.json: 'card' may use only what share.html shows: {error!r} in {text}")
    names = {p["name"] for p in w["projects"] if p["name"] not in NOT_PROJECTS} | {s[0] for p in w["projects"] for s in p["spaces"]}
    if any(name.lower() in text.lower() for name in names if len(name) > 2):
        raise SystemExit(f"story.json: 'card' names a project, and it is for the picture that hides them: {text}")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", help="the folder with wrap.json, for example ~/ai-wrap/2026")
    parser.add_argument("--share", action="store_true", help="write share.html without project names or the owner's words")
    parser.add_argument("--open", action="store_true", help="show the page in the browser")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")      # a pipe on Windows takes no Thai otherwise
    folder = os.path.abspath(os.path.expanduser(args.folder))
    with open(folder + "/wrap.json", encoding="utf-8") as handle:
        w = json.load(handle)
    if w.get("schema", 0) < NEEDS:
        raise SystemExit("wrap.json was written by an older collect.py: run it again first")
    custom = {}
    if os.path.isfile(folder + "/story.json") and not args.share:
        with open(folder + "/story.json", encoding="utf-8-sig") as handle:       # Notepad may put a mark in front
            custom = json.load(handle)
    if args.share:
        w = public(w)
    w["x"] = derive(w)
    w["story"] = write_story(w, custom)
    w["story"]["card"] = w["story"]["persona"] if args.share else card_persona(w, custom)
    w["private"] = not args.share
    with open(ASSETS + "/template.html", encoding="utf-8") as handle:
        page = handle.read()
    with open(ASSETS + "/gsap.min.js", encoding="utf-8") as handle:
        gsap = handle.read()
    fonts = {}
    for mark, name in (("__FONT__", "Chonburi-Regular"), ("__TEXTFONT__", "NotoSansThai")):
        with open(f"{ASSETS}/{name}.woff2", "rb") as handle:
            fonts[mark] = base64.b64encode(handle.read()).decode()
    data = json.dumps(w, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    for mark, font in fonts.items():
        page = page.replace(mark, font)
    page = page.replace("__GSAP__", gsap).replace("__YEAR__", str(w["meta"]["year"])).replace("__DATA__", data)
    target = folder + ("/share.html" if args.share else "/index.html")
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(page)
    os.chmod(target, 0o600)
    print(target, f"{len(page) / 1e3:.0f} kB", "" if custom or args.share else "(default sentences, no story.json)")
    if args.open:
        if not webbrowser.open(pathlib.Path(target).as_uri()):
            print("no browser found: open the file above yourself", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
