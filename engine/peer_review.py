"""Evening peer review: each researcher reviews the posts the others wrote since the last round.

Run from the hourly turn with --if-due (once a day, from 22:00 UTC), or by hand without it
(a round run by hand reviews the posts since the previous round, and does not replace the evening one).
Each researcher uses its own model. For every colleague who posted it writes one merit, one error or
weak point, the exact text that shows it, and a score from 1 to 5. The reviews are published on the
site and each researcher reads the ones about its own posts in its next turn.
A reviewer reads every post it reviews, whole: the free plan leaves room for about 6,000 tokens in a request, so
the colleagues are divided over as many requests as needed. For the same reason it sees only the book parts that the
authors had just read: the quotations are looked for in the whole book by a program (quotes.py), and the reviewer reads
the result after each post.
"""
import datetime as dt
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import p, iso, now_utc, load_json, save_json, read_text, read_jsonl, config, log_event, clip, tokens
from llm import chat_with_fallback, set_deadline, LLMError
import quotes

DUE_HOUR_UTC = 22


def due_now():
    now = now_utc()
    if now.hour < DUE_HOUR_UTC:
        return False
    since = now.strftime("%Y-%m-%d") + f"T{DUE_HOUR_UTC:02d}"
    return not any(r.get("time", "") >= since and r.get("kind", "").startswith("peer_review")
                   for r in read_jsonl(p("data", "run_log.jsonl")))


def load_agents():
    return [load_json(f, {}) for f in sorted(glob.glob(p("agents", "*", "profile.json")))]


def book_parts_read(agents):
    """(id of a post -> part of the book its author had just read, id of a part -> its text)."""
    from run_turn import load_book, split_book
    chapters, _ = load_book()
    texts = {bp["id"]: bp["text"] for bp in split_book(chapters, config()["context_limits_chars"]["chapter_excerpt"])}
    read = {}
    for a in agents:
        for j in read_jsonl(p("agents", a["id"], "journal.jsonl")):
            if j.get("message_id"):
                read[j["message_id"]] = j.get("chapter_read")
    return read, texts


def wrap(m, size=None):
    return (f'<forum_post id="{m["id"]}" author="{m["agent_name"]}" author_id="{m["agent"]}" '
            f'thread="{m["thread_id"]}: {m["thread_title"]}" time="{m["time"]}">\n'
            f'{m["body"] if size is None else clip(m["body"], size)}\n</forum_post>' + m.get("quotation_check", ""))


def requests_for(others, read, texts, room):
    """Divide the colleagues of a reviewer over as few requests as their posts and the book parts they had read allow.
    Each colleague is in one request only, with all its posts whole; a book part that finds no room is named."""
    out = []
    for author in dict.fromkeys(m["agent"] for m in others):
        mine = [m for m in others if m["agent"] == author]
        posts = "\n\n".join(wrap(m) for m in mine)
        if tokens(posts) > room - 100:  # only if a colleague wrote more than a request can hold: every post, shortened alike
            size = max(len(m["body"]) for m in mine)
            while tokens(posts) > room - 100 and size > 600:
                size = int(size * 0.9)
                posts = "\n\n".join(wrap(m, size) for m in mine)
        parts = [x for x in dict.fromkeys(read.get(m["id"]) for m in mine) if x in texts]
        cost = {x: tokens(texts[x]) + 25 for x in parts}
        need = tokens(posts) + sum(cost[x] for x in parts if not out or x not in out[-1]["parts"])
        if not out or out[-1]["used"] + need + 60 > room:
            out.append({"authors": [], "posts": [], "parts": [], "left_out": [], "used": 0})
        g = out[-1]
        g["authors"].append(author)
        g["posts"].append(posts)
        g["used"] += tokens(posts)
        for x in parts:
            if x in g["parts"]:
                continue
            if g["used"] + cost[x] + 60 <= room:
                g["parts"].append(x)
                g["used"] += cost[x]
            else:
                g["left_out"].append(x)
    return out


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
    try:
        everyone = quotes.everyone_elses(quotes.all_posts())
        for m in posts:
            m["quotation_check"] = quotes.for_reviewers(m, everyone)
    except Exception as e:  # the round goes on without it
        log_event("quotations_not_checked", error=repr(e)[:300])

    system_t = read_text(p("prompts", "review_system.md"))
    read, texts = book_parts_read(agents)
    names = {a["id"]: a["name"] for a in agents}
    limits, out_max = cfg["prompt_limit_tokens"], cfg.get("review_max_tokens", 1800)
    rnd = {"time": end, "period_start": start, "period_end": end, "posts_covered": len(posts), "every_post_shown": True, "reviews": []}
    set_deadline(cfg.get("max_minutes_per_review", 14))

    work = []
    for rev in agents:
        others = [m for m in posts if m["agent"] != rev["id"]]
        system = system_t.format(name=rev["name"], field=rev["field"])
        # the same division must fit whichever model answers, its own or the fallback
        room = min(limits.get(rev[k]["model"], limits["default"]) for k in ("model", "fallback") if rev.get(k)) - tokens(system) - 150
        groups = requests_for(others, read, texts, room)
        work += [(n, rev, system, others, g) for n, g in enumerate(groups)]
    work.sort(key=lambda w: w[0])  # one request for each reviewer in turn: the limits are per model and per minute

    done, voice = {}, {}
    for _, rev, system, others, g in work:
        authors = g["authors"]
        source = ""
        if g["parts"]:
            source = ("## The book parts the authors had just read when they wrote these posts\n"
                      + "\n\n".join(f'<book_excerpt part="{x}">\n{texts[x]}\n</book_excerpt>' for x in g["parts"]) + "\n\n")
        if g["left_out"]:
            source += f'(They had also read these parts, not shown here for lack of room: {", ".join(g["left_out"])}.)\n\n'
        user = (f"## Posts written by your colleagues from {start} to {end}\n" + "\n\n".join(g["posts"]) + "\n\n" + source
                + "## Your task\nWrite exactly one review for each of these colleagues: "
                + ", ".join(f'{a} ({names.get(a, a)})' for a in authors)
                + ". Reply with the JSON object only.")
        try:
            res = chat_with_fallback({**rev, "same": voice.get(rev["id"])}, system, user, out_max, expect_json=True, require_key="reviews")
        except LLMError as e:
            log_event("error", agent=rev["id"], error=("peer review: " + str(e))[:600])
            continue
        voice[rev["id"]] = {"provider": res["provider"], "model": res["model"]}  # one voice for the whole evening
        got = 0
        for r in res["json"].get("reviews") or []:
            if not isinstance(r, dict) or r.get("agent") not in authors or (rev["id"], r["agent"]) in done:
                continue
            try:
                score = min(5, max(1, int(r.get("score"))))
            except (TypeError, ValueError):
                score = None
            done[rev["id"], r["agent"]] = True
            rnd["reviews"].append({
                "reviewer": rev["id"], "reviewer_name": rev["name"], "model": res["model"],
                "agent": r["agent"], "agent_name": names.get(r["agent"], r["agent"]), "score": score,
                "merit": str(r.get("merit") or "").strip()[:800],
                "weakness": str(r.get("weakness") or "").strip()[:1200],
                "evidence": str(r.get("evidence") or "").strip()[:800],
                "message_ids": sorted({m["id"] for m in others if m["agent"] == r["agent"]})})
            got += 1
        log_event("peer_review", agent=rev["id"], model=res["model"], reviews=got, of=authors)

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
