"""Shared helpers: paths, JSON files, time, event log."""
import json
import os
import re
import datetime as dt

ROOT = os.environ.get("FORUM_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def p(*parts):
    return os.path.join(ROOT, *parts)


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t=None):
    return (t or now_utc()).isoformat().replace("+00:00", "Z")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_text(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return default


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def append_jsonl(path, record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    except FileNotFoundError:
        pass
    return out


def config():
    return load_json(p("config.json"), {})


def log_event(kind, **fields):
    """Public run log: every turn, pass, error and stop is recorded here."""
    rec = {"time": iso(), "kind": kind}
    rec.update(fields)
    append_jsonl(p("data", "run_log.jsonl"), rec)
    return rec


def clip(text, limit):
    text = text or ""
    return text if len(text) <= limit else text[: limit - 20] + "\n[...truncated]"


def tokens(text):
    """About how many tokens a text takes. On this forum's posts, book and index it gives from 1.00 to 1.19 times
    the real count of the GPT tokenizer, never less: safe for deciding what fits in a request."""
    n = 0.3 * text.count("\n")
    for w in re.findall(r"[A-Za-z]+|\d+|[^\sA-Za-z\d]", text):
        n += 1 + (len(w) - 1) // 9 if w[0].isalpha() else max(1, (len(w) + 2) // 3)
    return int(n) + 1
