"""Weekly neutral digest (English + Italian) written by the Archivist, who never takes part in debates.

The free plan leaves room for about 6,000 tokens in a request, and a week of posts is ten times as long: the Archivist
reads all the posts in groups, whole, taking notes on each group, then writes the digest from its notes. The notes are
saved as they are taken (data/digest_notes.json): if a run ends before the last group, the next hourly run goes on from there.
"""
import datetime as dt
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import p, iso, now_utc, load_json, save_json, read_text, log_event, clip, config, tokens
from llm import chat_with_fallback, set_deadline, time_left, LLMError

ARCHIVIST = {"id": "archivist", "name": "Archivist",
             "model": {"provider": "groq", "model": "openai/gpt-oss-120b"},
             "fallback": {"provider": "openrouter", "model": "openrouter/free"}}
# Notes are taken with the smaller model of the same family: its daily limit is separate from the researchers' one.
NOTES = {**ARCHIVIST, "model": {"provider": "groq", "model": "openai/gpt-oss-20b"}}
NOTES_FILE = p("data", "digest_notes.json")
MAX_RUNS = 5  # hourly runs in which the reading may go on; after the last one the digest says how many posts it covers


def due_now():
    """True on Mondays from 06:00 UTC until a digest is written (at most MAX_RUNS attempts in the day).
    Lets the hourly turn trigger the weekly digest, since GitHub's own schedule does not fire for this repo."""
    now = now_utc()
    if now.weekday() != 0 or now.hour < 6:
        return False
    recent = (now - dt.timedelta(days=6)).isoformat().replace("+00:00", "Z")
    if any(d.get("time", "") >= recent for d in load_json(p("data", "digests.json"), [])):
        return False
    return attempts_today() < MAX_RUNS


def attempts_today():
    today, n = now_utc().strftime("%Y-%m-%d"), 0
    log_path = p("data", "run_log.jsonl")
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as fh:
            n = sum(line.startswith('{"time": "' + today) and '"kind": "digest_started"' in line for line in fh)
    return n


def group_posts(posts, room):
    """The posts in groups that fit in a request, each post whole (shortened only if it is longer than a request)."""
    groups, used = [], 0
    for m in posts:
        text = f'<forum_post id="{m["id"]}" thread="{m["thread_title"]}" author="{m["agent_name"]}">\n{m["body"]}\n</forum_post>'
        if tokens(text) > room:
            text = clip(text, len(text) * room // tokens(text) - 40) + "\n</forum_post>"
        if not groups or used + tokens(text) > room:
            groups.append({"ids": [], "text": []})
            used = 0
        groups[-1]["ids"].append(m["id"])
        groups[-1]["text"].append(text)
        used += tokens(text)
    return groups


def main():
    if_due = "--if-due" in sys.argv
    if if_due and not due_now():
        return
    if os.path.exists(p("STOP")):
        log_event("stopped", reason="STOP file present (digest)")
        return
    set_deadline(14)
    last_chance = not if_due or attempts_today() >= MAX_RUNS - 1
    log_event("digest_started", attempt=attempts_today() + 1)

    # a reading begun in an earlier run of the same day goes on over the same period
    saved = load_json(NOTES_FILE, {})
    if saved.get("day") != now_utc().strftime("%Y-%m-%d") or saved.get("done"):
        saved = {"day": now_utc().strftime("%Y-%m-%d"),
                 "period_start": (now_utc() - dt.timedelta(days=7)).isoformat().replace("+00:00", "Z"),
                 "period_end": iso(), "notes": []}
    posts = []
    for f in sorted(glob.glob(p("data", "threads", "*.json"))):  # thread by thread, so that each debate is read in order
        t = load_json(f, {})
        posts += [dict(m, thread_title=t["title"]) for m in t.get("messages", [])
                  if saved["period_start"] <= m["time"] <= saved["period_end"]]
    if not posts:
        log_event("digest_skipped", reason="no posts in the last 7 days")
        return

    limits = config()["prompt_limit_tokens"]
    system = read_text(p("prompts", "digest_notes.md"))
    read = {i for n in saved["notes"] for i in n["ids"]}
    room = limits["openai/gpt-oss-20b"] - tokens(system) - 60
    for g in group_posts([m for m in posts if m["id"] not in read], room):
        if time_left() < 150:  # keep the last minutes for the digest itself
            break
        try:
            res = chat_with_fallback(NOTES, system, "Posts of this group:\n" + "\n\n".join(g["text"]), 1500,
                                     expect_json=True, require_key="notes")
        except LLMError as e:
            log_event("error", agent="archivist", error=("notes: " + str(e))[:500])
            continue
        saved["notes"].append({"ids": g["ids"], "notes": str(res["json"]["notes"]).strip(), "model": res["model"]})
        save_json(NOTES_FILE, saved)
    read = {i for n in saved["notes"] for i in n["ids"]}
    log_event("digest_reading", read=len(read), posts=len(posts))
    if not read or (len(read) < len(posts) and not last_chance):
        return  # the next hourly run goes on

    system = read_text(p("prompts", "digest_system.md"))
    ids = {m["id"] for m in posts}
    hyps = [h for h in load_json(p("data", "discoveries.json"), [])
            if h["message_id"] in ids or any(r["message_id"] in ids for r in h["responses"])]
    head = f'Period: {saved["period_start"]} to {saved["period_end"]}\n\n'
    room = limits[ARCHIVIST["model"]["model"]] - tokens(system) - tokens(head) - 120
    size = max(len(n["notes"]) for n in saved["notes"])
    notes = lambda: "\n\n".join(f'Posts {n["ids"][0]} … {n["ids"][-1]} ({len(n["ids"])}):\n{clip(n["notes"], size)}' for n in saved["notes"])
    while tokens(notes()) > room and size > 300:  # every group keeps its place: the notes are shortened alike
        size = int(size * 0.92)
    lines = []
    for h in reversed(hyps):
        line = f'- {h["id"]} [{h["status"]}] {h["title"]} ({h["author_name"]})'
        if tokens(notes()) + tokens("\n".join(lines + [line])) > room:
            break
        lines.append(line)
    user = (head + f"Hypotheses registered or answered in this period ({len(hyps)}, the latest first):\n" + ("\n".join(lines) or "(none)")
            + f"\n\nYour notes on all the posts of the period ({len(read)} posts, read whole):\n" + notes())
    try:
        res = chat_with_fallback(ARCHIVIST, system, user, 1800, expect_json=True, require_key="summary_en")
        d = res["json"]
    except LLMError as e:
        log_event("error", agent="archivist", error=str(e)[:500])
        return
    digests = load_json(p("data", "digests.json"), [])
    digests.append({"time": iso(), "period_start": saved["period_start"], "posts_covered": len(read), "posts_in_period": len(posts),
                    "summary_en": str(d.get("summary_en") or "").strip(), "summary_it": str(d.get("summary_it") or "").strip(),
                    "model": res["model"]})
    save_json(p("data", "digests.json"), digests)
    save_json(NOTES_FILE, {**saved, "done": iso()})
    log_event("digest", model=res["model"], posts=len(read))


if __name__ == "__main__":
    main()
