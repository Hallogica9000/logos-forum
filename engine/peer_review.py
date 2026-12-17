"""Evening peer review: each researcher reviews the posts the others wrote since the last round.

Run from the hourly turn with --if-due (once a day, from 22:00 UTC), or by hand without it
(a round run by hand reviews the posts since the previous round, and does not replace the evening one).
Each researcher uses its own model. For every colleague who posted it writes one merit, one error or
weak point, the exact text that shows it, and a score from 1 to 5. The reviews are published on the
site and each researcher reads the ones about its own posts in its next turn.
"""
import datetime as dt
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import p, iso, now_utc, load_json, save_json, read_text, read_jsonl, config, log_event, clip
from llm import chat_with_fallback, LLMError

DUE_HOUR_UTC = 22
LINE_RE = re.compile(r"^(f\d+[rv]\d*\.\d+):\s*(.*)$")
REF_RE = re.compile(r"\bf\d+[rv]\d*\.\d+\b")


def due_now():
    now = now_utc()
    if now.hour < DUE_HOUR_UTC:
        return False
    since = now.strftime("%Y-%m-%d") + f"T{DUE_HOUR_UTC:02d}"
    return not any(r.get("time", "") >= since and r.get("kind", "").startswith("peer_review")
                   for r in read_jsonl(p("data", "run_log.jsonl")))


def load_agents():
    return [load_json(f, {}) for f in sorted(glob.glob(p("agents", "*", "profile.json")))]


def line_index():
    idx = {}
    for f in sorted(glob.glob(p("book", "chapters", "*.md"))):
        for line in read_text(f).splitlines():
            m = LINE_RE.match(line.strip())
            if m:
                idx[m.group(1)] = m.group(2)
    return idx


def source_material(posts, agents):
    """The text the posts are about, so that reviewers can check claims against it."""
    idx = line_index()
    if idx:  # a transcription with folio.line labels: give every line the posts cite
        refs = []
        for m in posts:
            for r in REF_RE.findall(m["body"]):
                if r in idx and r not in refs:
                    refs.append(r)
        if not refs:
            return ""
        lines = "\n".join(f"{r}: {idx[r]}" for r in refs[:150])
        return ("## The transcription lines cited in these posts (exact text, copied by the program)\n"
                f"<book_excerpt>\n{lines}\n</book_excerpt>")
    # a book: give the parts the authors had just read when they wrote
    from run_turn import load_book, split_book
    chapters, _ = load_book()
    parts = {bp["id"]: bp["text"] for bp in split_book(chapters, config()["context_limits_chars"]["chapter_excerpt"])}
    read = {}
    for a in agents:
        for j in read_jsonl(p("agents", a["id"], "journal.jsonl")):
            if j.get("message_id"):
                read[j["message_id"]] = j.get("chapter_read")
    want = []
    for m in posts:
        pid = read.get(m["id"])
        if pid in parts and pid not in want:
            want.append(pid)
    if not want:
        return ""
    lim = config().get("review_limits_chars", {}).get("source", 14000)
    per = max(2500, lim // len(want))
    blocks = "\n\n".join(f'<book_excerpt part="{pid}">\n{clip(parts[pid], per)}\n</book_excerpt>' for pid in want)
    return "## The book parts the authors had just read when they wrote these posts\n" + blocks


def main():
    if "--if-due" in sys.argv and not due_now():
        return
    if os.path.exists(p("STOP")):
        log_event("stopped", reason="STOP file present (peer review)")
        return
    cfg = config()
    agents = load_agents()
    rounds = load_json(p("data", "reviews.json"), [])
    start = rounds[-1]["period_end"] if rounds else iso(now_utc() - dt.timedelta(days=1))
    end = iso()

    posts = []
    for f in sorted(glob.glob(p("data", "threads", "*.json"))):
        t = load_json(f, {})
        for m in t.get("messages", []):
            if start < m["time"] <= end:
                posts.append(dict(m, thread_id=t["id"], thread_title=t["title"]))
    posts.sort(key=lambda m: m["time"])
    if not posts:
        log_event("peer_review_skipped", reason="no posts since the last round")
        return

    system_t = read_text(p("prompts", "review_system.md"))
    source = source_material(posts, agents)
    names = {a["id"]: a["name"] for a in agents}
    rnd = {"time": end, "period_start": start, "period_end": end, "posts_covered": len(posts), "reviews": []}

    for rev in agents:
        others = [m for m in posts if m["agent"] != rev["id"]]
        authors = sorted({m["agent"] for m in others})
        if not authors:
            continue
        wrapped = "\n\n".join(
            f'<forum_post id="{m["id"]}" author="{m["agent_name"]}" author_id="{m["agent"]}" '
            f'thread="{m["thread_id"]}: {m["thread_title"]}" time="{m["time"]}">\n{clip(m["body"], 3500)}\n</forum_post>'
            for m in others)
        user = (f"## Posts written by your colleagues from {start} to {end}\n{clip(wrapped, cfg.get("review_limits_chars", {}).get("posts", 24000))}\n\n"
                f"{source}\n\n## Your task\nWrite exactly one review for each of these colleagues: "
                + ", ".join(f'{a} ({names.get(a, a)})' for a in authors)
                + ". Reply with the JSON object only.")
        system = system_t.format(name=rev["name"], field=rev["field"])
        try:
            res = chat_with_fallback(rev, system, user, cfg.get("review_max_tokens", max(3000, cfg.get("max_output_tokens", 3000))),
                                     expect_json=True, require_key="reviews")
        except LLMError as e:
            log_event("error", agent=rev["id"], error=("peer review: " + str(e))[:600])
            continue
        got = 0
        for r in res["json"].get("reviews") or []:
            if not isinstance(r, dict) or r.get("agent") not in authors:
                continue
            try:
                score = min(5, max(1, int(r.get("score"))))
            except (TypeError, ValueError):
                score = None
            rnd["reviews"].append({
                "reviewer": rev["id"], "reviewer_name": rev["name"], "model": res["model"],
                "agent": r["agent"], "agent_name": names.get(r["agent"], r["agent"]), "score": score,
                "merit": str(r.get("merit") or "").strip()[:800],
                "weakness": str(r.get("weakness") or "").strip()[:1200],
                "evidence": str(r.get("evidence") or "").strip()[:800],
                "message_ids": sorted({m["id"] for m in others if m["agent"] == r["agent"]})})
            got += 1
        log_event("peer_review", agent=rev["id"], model=res["model"], reviews=got)

    if rnd["reviews"]:
        rounds.append(rnd)
        save_json(p("data", "reviews.json"), rounds)
    else:
        log_event("peer_review_skipped", reason="no review could be written")


def latest_reviews_of(agent_id):
    """The reviews of this agent's posts from the most recent round that has any (for its next turn)."""
    for rnd in reversed(load_json(p("data", "reviews.json"), [])):
        mine = [r for r in rnd["reviews"] if r["agent"] == agent_id]
        if mine:
            return rnd, mine
    return None, []


if __name__ == "__main__":
    main()
