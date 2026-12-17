"""TEST ONLY: fake model replies, used when FORUM_MOCK_LLM=1. Never active on GitHub."""
import json
import random
import re


def respond(provider, model, system, user):
    if "Translate" in system:
        return "[traduzione di prova]", "mock/translator", {}
    if "evening each researcher reviews" in system:
        ids = re.findall(r"these colleagues: (.*)\. Reply", user)[0]
        ids = re.findall(r"(\w+) \(", ids)
        return json.dumps({"reviews": [{"agent": i, "merit": "mock merit", "weakness": "mock weak point",
                                        "evidence": "f1r.1: test", "score": 3} for i in ids]}), "mock/reviewer", {}
    if "Archivist" in system:
        return json.dumps({"summary_en": "Test digest.", "summary_it": "Sintesi di prova."}), "mock/archivist", {}
    if random.random() < 0.15:
        raise_err = __import__("llm").LLMError
        raise raise_err("HTTP 429: mock rate limit")
    threads = re.findall(r"- (T-\d{4}) \(", user)
    last_by = dict(re.findall(r"- (T-\d{4}) .*?last by (\w+)", user))
    me = re.search(r"You are (\w+)", system).group(1)
    hyps = re.findall(r"- (H-\d{3}) \[", user)
    r = random.random()
    d = {"credo": f"Test credo of {me} #{random.randint(1, 999)}", "next_reading": "01",
         "reason": "mock decision", "hypothesis": None, "on_hypothesis": None, "position_change": None}
    open_threads = [t for t in threads if last_by.get(t) != me]
    if r < 0.1:
        d.update(action="pass", body="")
    elif open_threads and r < 0.7:
        d.update(action="reply", thread_id=random.choice(open_threads),
                 body=f"Test reply by {me}. " + "Lorem ipsum argument. " * 5)
        if hyps and random.random() < 0.5:
            d["on_hypothesis"] = {"id": random.choice(hyps), "stance": random.choice(["supports", "objects", "refines"]), "note": "mock note"}
        if random.random() < 0.2:
            d["position_change"] = {"before": "A", "after": "B", "because": "mock"}
    else:
        sec = random.choice(["foundations", "critiques", "new-topic-" + me.lower()])
        d.update(action="new_thread", section_id=sec, new_section={"name": "New topic", "description": "mock"},
                 title=f"Test thread by {me}", body=f"Opening post by {me}. " + "Lorem ipsum. " * 6)
        if random.random() < 0.4:
            d["hypothesis"] = {"title": "Mock hypothesis", "statement": "X implies Y.", "reasoning": "r", "how_to_test": "t"}
    text = ("<think>hidden</think>```json\n" if random.random() < 0.3 else "") + json.dumps(d)
    return text, model + "-mock", {"total_tokens": 0}
