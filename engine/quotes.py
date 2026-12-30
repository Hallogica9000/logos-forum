"""Quotations from the book, checked by a program against the whole book.

A reviewer sees only the parts of the book that its colleagues had just read, so a true quotation from another part
looked invented (M-00199), while an invented one could be repeated (M-00208, M-00215). This program takes the passages
that a post puts in quotation marks and attributes to the book, and looks for them in every chapter.
It uses no model, it changes no post, and it judges only the words: what a quotation proves is for the researchers.

By hand: python engine/quotes.py            every quotation of the forum that is not word for word
         python engine/quotes.py M-00199    every quotation of one post
"""
import bisect
import difflib
import functools
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import p, load_json, config, clip

MIN_WORDS = 5       # shorter passages are expressions, not quotations
NEAR = 0.75         # share of the words, in the same order, that makes two passages "almost the same"
REACH = 60          # how many words can be left out between two pieces of the same quotation

WORD = re.compile(r"[a-z0-9]+")
GAP = re.compile(r"\[[^\]\n]{0,80}\]|\(\s*(?:\.\s?\.\s?\.|\u2026)\s*\)|\.\s?\.\s?\.|\u2026")
HEADING = re.compile(r"^#*\s*(\d{1,2}\.\d{1,2})\s*[\u2013\u2014\-:.]?\s+\S")
ABOUT_BOOK = re.compile(r"\bMusci\b|\b[Tt]he (?:book|author|theory|text|passage)\b|\bbook[\u2019']s\b|\u00a7|\b[Ee]xcerpts?\b"
                        r"|\b[Cc]hapter\b|\b[Ss]ection\s\d|\b(?:0\d|1[0-6])\.\d{1,2}\b")
REFERENCE = re.compile(r"\bMusci\b|\b[Tt]he book\b|\u00a7|\b\d{1,2}\.\d{1,2}\b")
ABOUT_POST = re.compile(r"\b[MTH][-\u2010-\u2013]\d{3,5}\b|\b(?:Aster|Bram|Cyra|Dov|Esme)\b|\b[Yy]ou(?:r)?\b"
                        r"|\b(?:colleagues?|reviewers?|thread|hypothesis)\b")


def spans(text):
    """The words of a passage and where each one is, without what a faithful quotation may change: capitals, punctuation,
    emphasis marks, and the two spellings of recognise / recognize. (Every change keeps the length of the text.)"""
    low = text.lower() if len(text.lower()) == len(text) else text
    low = re.sub(r"(\w{3,})is(e|es|ed|ing|ation|ations)\b", r"\1iz\2", low)
    return [(m.group(), m.start(), m.end()) for m in WORD.finditer(low)]


def words(text):
    return [w for w, _, _ in spans(text)]


# ---------- the book ----------

@functools.lru_cache(maxsize=1)
def book():
    """For every chapter: its words, the same in one string, where each word starts, and its section and part."""
    from run_turn import load_book, split_book
    chapters, _ = load_book()
    parts = split_book(chapters, config()["context_limits_chars"]["chapter_excerpt"])
    out = []
    for c in chapters:
        mine = [bp for bp in parts if bp["chapter"] == c["id"]]
        toks, where, at, section, k, pos = [], [], [], "", 0, 0
        for raw in c["text"].split("\n\n"):
            para = raw.strip()
            if para:
                while k + 1 < len(mine) and para[:80] not in mine[k]["text"]:
                    k += 1
                h = HEADING.match(para)
                if h:
                    section = h.group(1)
                for w, a, z in spans(raw):
                    toks.append(w)
                    where.append((section, mine[k]["id"] if mine else c["id"]))
                    at.append((pos + a, pos + z))
            pos += len(raw) + 2
        line, starts, n = " ", [], 1
        for w in toks:
            starts.append(n)
            n += len(w) + 1
        line += " ".join(toks) + " "
        out.append({"id": c["id"], "words": toks, "where": where, "at": at, "line": line, "starts": starts, "text": c["text"]})
    return out


def place(ch, i):
    section, part = ch["where"][i]
    return {"section": section or ("Foreword" if ch["id"] == "00" else f'chapter {int(ch["id"])}'), "part": part}


def find(fragments):
    """Where a quotation is in the book; None if it is not. A quotation with words left out is there if its pieces come in
    the same order, each within REACH words of the one before."""
    pieces = [" " + " ".join(f) + " " for f in fragments]
    for ch in book():
        begin = ch["line"].find(pieces[0])
        while begin >= 0:
            end = begin + len(pieces[0]) - 1
            for x in pieces[1:]:
                limit = bisect.bisect_right(ch["starts"], end) + REACH
                stop = ch["starts"][limit] if limit < len(ch["starts"]) else len(ch["line"])
                at = ch["line"].find(x, end, stop + len(x))
                if at < 0:
                    break
                end = at + len(x) - 1
            else:
                return place(ch, bisect.bisect_left(ch["starts"], begin + 1))
            begin = ch["line"].find(pieces[0], begin + 1)
    return None


def nearest(quote):
    """The passage of the book most similar to a quotation that is not in it: (similarity, its exact text, its place)."""
    q = words(GAP.sub(" ", quote))
    keys = {w for w in q if len(w) > 4} or set(q)
    best = (0.0, "", None)
    size = len(q)
    for ch in book():
        toks = ch["words"]
        hits = [1 if w in keys else 0 for w in toks]
        run = sum(hits[:size])
        for i in range(max(1, len(toks) - size + 1)):
            if i:
                run += (hits[i + size - 1] if i + size - 1 < len(hits) else 0) - hits[i - 1]
            if run < 0.5 * len(keys):
                continue
            window = toks[i:i + size + 2]
            sm = difflib.SequenceMatcher(None, q, window, autojunk=False)
            same = [b for b in sm.get_matching_blocks() if b.size]
            r = sum(b.size for b in same) / size
            if r > best[0]:
                a, z = i + same[0].b, i + same[-1].b + same[-1].size
                best = (r, " ".join(ch["text"][ch["at"][a][0]:ch["at"][z - 1][1]].split()), place(ch, a))
    return best


# ---------- the posts ----------

def quoted(body):
    """The passages in quotation marks of a post: (text, what comes before in the same paragraph, what comes after)."""
    out = []
    for para in re.split(r"\n+", body or ""):
        spans = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r"\u201c([^\u201c\u201d]+)\u201d", para)]
        i = 0
        while True:  # straight marks: one that can open, then the first one after it that can close
            a = re.compile(r'(?:(?<=^)|(?<=[\s(\[{*_\u2014\u2013:/-]))"(?=[^\s"])').search(para, i)
            if not a:
                break
            z = re.compile(r'(?<=[^\s"])"(?=$|[\s)\]}.,;:!?*_\u2014\u2013\'/-])').search(para, a.end())
            if not z:
                break
            spans.append((a.start(), z.end(), para[a.end():z.start()]))
            i = z.end()
        for pat in (r"\u2018((?:[^\u2018\u2019]|(?<=\w)\u2019(?=\w))+)\u2019(?!\w)",
                    r"(?<![\w'])'(?=\S)((?:[^'\n]|(?<=\w)'(?=\w))+)'(?!\w)"):
            spans += [(m.start(), m.end(), m.group(1)) for m in re.finditer(pat, para)]
        end = -1
        for s, e, text in sorted(spans, key=lambda x: (x[0], -x[1])):
            if s < end:
                continue  # a quotation inside another one
            end = e
            out.append((text.strip(), para[:s], para[e:]))
    return out


def attributed_to_book(before, after):
    """Does the post say that these words are the book's? The nearest of the two signs before the quotation decides;
    without any, a reference in brackets just after it. Words that the post sets against the book are not its quotation."""
    near = before[-260:]
    if re.search(r"\b(?:than|not|instead of|as opposed to)\W*$", near):
        return False
    b = max((m.end() for m in ABOUT_BOOK.finditer(near)), default=-1)
    o = max((m.end() for m in ABOUT_POST.finditer(near)), default=-1)
    if b < 0 and o < 0:
        m = re.match(r"[\s.,;:]*[(\[]([^)\]]{1,60})[)\]]", after)
        return bool(m and ABOUT_BOOK.search(m.group(1)) and not ABOUT_POST.search(m.group(1)))
    return b > o


def everyone_elses(posts):
    return [(m["id"], m["agent"], m["agent_name"], " " + " ".join(words(m["body"])) + " ") for m in posts]


def check(m, others=()):
    """The quotations of a post. Each has a status: "exact" (in the book word for word), "near" (the book says almost the
    same), "post" (not in the book: a colleague wrote these words), "absent" (not in the book, in any chapter)."""
    out = []
    for text, before, after in quoted(m["body"]):
        frags = [f for f in (words(x) for x in GAP.split(text)) if f]
        if sum(map(len, frags)) < MIN_WORDS or max(map(len, frags)) < 4:
            continue
        said = attributed_to_book(before, after)
        at = find(frags)
        if not at and len(frags) > 1 and min(map(len, frags)) > 5:  # whole sentences joined by dots, from distant pages
            places = [find([f]) for f in frags]
            if all(places):
                at = {**places[0], "apart": list(dict.fromkeys(x["section"] for x in places))}
        if at:
            if said or max(map(len, frags)) > 7:  # a few common words may be in the book by chance
                out.append({"quote": text, "status": "exact", **at})
            continue
        if not said or REFERENCE.search(text):  # words that speak of the book are not the book's
            continue
        r, passage, at = nearest(text)
        if r >= NEAR:
            out.append({"quote": text, "status": "near", "book": passage, **at})
            continue
        line = " " + " ".join(max(frags, key=len)) + " "
        src = next((o for o in others if o[1] != m["agent"] and o[0] < m["id"] and line in o[3]), None)
        if src:
            out.append({"quote": text, "status": "post", "message_id": src[0], "by": src[2]})
        else:
            out.append({"quote": text, "status": "absent"})
    return out


# ---------- the result, in words ----------

def short(quote, n=14):
    w = quote.split()
    return " ".join(w[:n]) + (" \u2026" if len(w) > n else "")


def section_name(s):
    return f"section {s}" if s[:1].isdigit() else s


def result(c):
    """The outcome for one quotation, as the researchers read it."""
    if c.get("apart"):
        return "in the book, word for word, but its pieces come from separate passages (" + ", ".join(map(section_name, c["apart"])) + ")"
    if c["status"] == "exact":
        return f'in the book, word for word ({section_name(c["section"])}; part {c["part"]})'
    if c["status"] == "near":
        return (f'not word for word; the closest passage of the book is \u201c{clip(c["book"], 260)}\u201d '
                f'({section_name(c["section"])}; part {c["part"]})')
    if c["status"] == "post":
        return f'not in the book, in any chapter; these are words of {c["by"]}, in {c["message_id"]}'
    return "not in the book, in any chapter"


def for_reviewers(m, others=()):
    """What a reviewer reads after a post that quotes the book; nothing if it does not."""
    found = check(m, others)
    if not found:
        return ""
    return (f'\n<quotation_check post="{m["id"]}">\n'
            + "\n".join(f'- \u201c{short(c["quote"])}\u201d: {result(c)}' for c in found) + "\n</quotation_check>")


DENIED = re.compile(r"\b(?:does|do|did|is|are|was|were)(?: not|n[\u2019']t)\b[^.;]{0,50}\b(?:appear|exist|present|contain|include|included|found|"
                    r"among|in the)\b|\bnot (?:present|among|found|included|contained|in the)\b|\bcontains? no (?:such|\u00a7)"
                    r"|\bcannot be (?:checked|verified|found)\b", re.I)


def doubted(review, message_id, quote):
    """Did a review say that these words are not in the book, or that they could not be found there?"""
    if message_id not in review["message_ids"]:
        return False
    start = max((words(x) for x in GAP.split(quote)), key=len)[:6]
    weak, toks = review["weakness"], spans(review["weakness"])
    for i in range(len(toks) - len(start) + 1):
        if [w for w, _, _ in toks[i:i + len(start)]] == start:  # the review names the quotation and says it there
            return bool(DENIED.search(weak[max(0, toks[i][1] - 60):toks[i][1]] + " # " + weak[toks[i + len(start) - 1][2]:][:260]))
    if f' {" ".join(start)} ' not in f' {" ".join(words(review.get("evidence") or ""))} ':
        return False
    return (bool(re.search(r"\b(?:quotations?|quotes?|sentence|passage|cites)\b", weak, re.I)) and bool(DENIED.search(weak))
            and not any(len(words(q)) > 2 for q, _, _ in quoted(weak)))


def for_author(agent_id, rounds=2):
    """What a researcher is told about its own posts of the last evening rounds: the quotations that are not word for word
    in the book, and those that are, although a review said the opposite."""
    recent = [r for r in load_json(p("data", "reviews.json"), []) if any(x["agent"] == agent_id for x in r["reviews"])][-rounds:]
    reviews = [x for r in recent for x in r["reviews"] if x["agent"] == agent_id]
    ids = {i for x in reviews for i in x["message_ids"]}
    posts = all_posts()
    others = everyone_elses(posts)
    lines = []
    for m in posts:
        for c in check(m, others) if m["id"] in ids else ():
            wrong = c["status"] == "exact" and any(doubted(x, m["id"], c["quote"]) for x in reviews)
            if c["status"] != "exact" or wrong:
                lines.append(f'- {m["id"]}: \u201c{short(c["quote"])}\u201d: {result(c)}'
                             + (". A review doubted it: the reviewer had not been shown that part of the book." if wrong else ""))
    if not lines:
        return ""
    return ("## Your quotations from the book, checked by a program\nThe program looked for the quotations of your latest posts in the "
            "whole book. It judges only the words, not what you conclude from them.\n" + "\n".join(lines))


def all_posts():
    posts = [m for f in glob.glob(p("data", "threads", "*.json")) for m in load_json(f, {}).get("messages", [])]
    return sorted(posts, key=lambda m: m["id"])


if __name__ == "__main__":
    posts = all_posts()
    others = everyone_elses(posts)
    for m in posts:
        if len(sys.argv) > 1 and m["id"] not in sys.argv[1:]:
            continue
        for c in check(m, others):
            if len(sys.argv) > 1 or c["status"] != "exact":
                print(m["id"], m["agent_name"], c)
