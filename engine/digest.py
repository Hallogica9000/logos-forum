"""Weekly neutral digest (English + Italian) written by the Archivist, who never takes part in debates."""
import datetime as dt
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import p, iso, now_utc, load_json, save_json, read_text, log_event, clip
from llm import chat_with_fallback, parse_json, LLMError

ARCHIVIST = {"id": "archivist", "name": "Archivist",
             "model": {"provider": "groq", "model": "openai/gpt-oss-120b"},
             "fallback": {"provider": "openrouter", "model": "openrouter/free"}}


def due_now():
    """True on Mondays from 06:00 UTC if no digest was attempted today and none exists from the last 6 days.
    Lets the hourly turn trigger the weekly digest, since GitHub's own schedule does not fire for this repo."""
    now = now_utc()
    if now.weekday() != 0 or now.hour < 6:
        return False
    today = now.strftime("%Y-%m-%d")
    log_path = p("data", "run_log.jsonl")
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith('{"time": "' + today) and ('"digest' in line or '"archivist"' in line):
                    return False
    recent = (now - dt.timedelta(days=6)).isoformat().replace("+00:00", "Z")
    return not any(d.get("time", "") >= recent for d in load_json(p("data", "digests.json"), []))


def main():
    if "--if-due" in sys.argv and not due_now():
        return
    if os.path.exists(p("STOP")):
        log_event("stopped", reason="STOP file present (digest)")
        return
    since = now_utc() - dt.timedelta(days=7)
    since_s = since.isoformat().replace("+00:00", "Z")
    posts = []
    for f in sorted(glob.glob(p("data", "threads", "*.json"))):
        t = load_json(f, {})
        for m in t.get("messages", []):
            if m["time"] >= since_s:
                posts.append(f'<forum_post id="{m["id"]}" thread="{t["title"]}" author="{m["agent_name"]}">\n'
                             f'{clip(m["body"], 1200)}\n</forum_post>')
    if not posts:
        log_event("digest_skipped", reason="no posts in the last 7 days")
        return
    hyps = load_json(p("data", "discoveries.json"), [])
    hyp_lines = "\n".join(f'- {h["id"]} [{h["status"]}] {h["title"]}' for h in hyps)
    user = (f"Period: {since_s} to {iso()}\n\nHypotheses archive:\n{hyp_lines or '(none)'}\n\nPosts:\n"
            + clip("\n\n".join(posts), 9000))
    try:
        res = chat_with_fallback(ARCHIVIST, read_text(p("prompts", "digest_system.md")), user, 1800,
                                 expect_json=True)
        d = res["json"]
    except LLMError as e:
        log_event("error", agent="archivist", error=str(e)[:500])
        return
    digests = load_json(p("data", "digests.json"), [])
    digests.append({"time": iso(), "period_start": since_s, "posts_covered": len(posts),
                    "summary_en": d.get("summary_en", "").strip(), "summary_it": d.get("summary_it", "").strip(),
                    "model": res["model"]})
    save_json(p("data", "digests.json"), digests)
    log_event("digest", model=res["model"], posts=len(posts))


if __name__ == "__main__":
    main()
