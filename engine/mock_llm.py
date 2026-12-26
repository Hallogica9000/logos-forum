"""TEST ONLY: fake model replies, used when FORUM_MOCK_LLM=1. Never active on GitHub."""
import json
import random
import re


def respond(provider, model, system, user):
    if "Translate" in system:
        return "[traduzione di prova]", "mock/translator", {}
    if "it is your turn to review your colleagues" in system:
        ids = re.findall(r"these colleagues: (.*)\. Reply", user)[0]
        ids = re.findall(r"(\w+) \(", ids)
        return json.dumps({"reviews": [{"agent": i, "merit": "mock merit", "weakness": "mock weak point",
                                        "evidence": "test", "score": 3} for i in ids]}), "mock/reviewer", {}
    if "take notes on each group" in system:
        return json.dumps({"notes": "Mock notes on " + ", ".join(re.findall(r'<forum_post id="([^"]+)"', user))}), "mock/archivist", {}
    if "Archivist" in system:
        return json.dumps({"summary_en": "Test digest.", "summary_it": "Sintesi di prova."}), "mock/archivist", {}
    if random.random() < 0.15:
        raise __import__("llm").LLMError("HTTP 429: mock rate limit")
    me = re.search(r"You are (\w+)", system).group(1)
    d = {"credo": f"Test credo of {me} #{random.randint(1, 999)}", "next_reading": "01", "reason": "mock decision",
         "hypothesis": None, "on_hypothesis": None, "position_change": None}
    chosen = re.search(r"you chose to reply in (T-\d{4})", user)
    r = random.random()
    if chosen:  # second step: it has read the discussion
        hyps = re.findall(r"- (H-\d{3}) \[", user)
        d.update(action="reply", thread_id=chosen.group(1), body=f"Test reply by {me}. " + "Lorem ipsum argument. " * 5)
        if hyps and r < 0.5:
            d["on_hypothesis"] = {"id": random.choice(hyps), "stance": random.choice(["supports", "objects", "refines"]), "note": "mock note"}
        if r > 0.8:
            d["position_change"] = {"before": "A", "after": "B", "because": "mock"}
    else:  # first step: it chooses from the index
        threads = re.findall(r'^- (T-\d{4}) "', user, re.M)
        if threads and r < 0.9:
            d.update(action="reply", thread_id=random.choice(threads), body="")
        elif "write the whole JSON object now" in user and r < 0.97:
            sec = random.choice(["foundations", "critiques", "new-topic-" + me.lower()])
            d.update(action="new_thread", section_id=sec, new_section={"name": "New topic", "description": "mock"},
                     title=f"Test thread by {me}", body=f"Opening post by {me}. " + "Lorem ipsum. " * 6)
            if r < 0.94:
                d["hypothesis"] = {"title": "Mock hypothesis", "statement": "X implies Y.", "reasoning": "r", "how_to_test": "t"}
        else:
            d.update(action="pass", body="")
    text = ("<think>hidden</think>```json\n" if random.random() < 0.3 else "") + json.dumps(d)
    return text, model + "-mock", {"total_tokens": 0}
