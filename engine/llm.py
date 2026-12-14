"""Calls to OpenAI-compatible chat APIs (Groq, OpenRouter). Standard library only."""
import json
import os
import re
import time
import urllib.request
import urllib.error

from common import config


class LLMError(Exception):
    pass


def _post(url, key, payload, timeout=180):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-Title": "LOGOS-infinity AI Research Forum",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise LLMError(f"HTTP {e.code}: {body}")
    except Exception as e:  # network errors, timeouts
        raise LLMError(str(e))


def chat(provider, model, system, user, max_tokens):
    """Return (text, model_actually_used, usage). Raises LLMError."""
    if os.environ.get("FORUM_MOCK_LLM"):
        import mock_llm
        return mock_llm.respond(provider, model, system, user)

    cfg = config()["providers"][provider]
    key = os.environ.get(cfg["key_env"], "").strip()
    if not key:
        raise LLMError(f"missing secret {cfg['key_env']}")
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "temperature": 0.8,
    }
    if provider == "groq" and model.startswith("openai/gpt-oss"):
        payload["reasoning_effort"] = "low"
    data = _post(cfg["url"], key, payload)
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise LLMError(f"unexpected response: {str(data)[:300]}")
    return text, data.get("model", model), data.get("usage", {})


def chat_with_fallback(profile, system, user, max_tokens):
    """Try the agent's own model, then its fallback. Returns dict with text/model/provider/usage/errors."""
    errors = []
    for slot in ("model", "fallback"):
        spec = profile.get(slot)
        if not spec:
            continue
        for attempt in range(2):
            try:
                text, used, usage = chat(spec["provider"], spec["model"], system, user, max_tokens)
                return {"text": text, "model": used, "provider": spec["provider"],
                        "usage": usage, "errors": errors, "used_fallback": slot == "fallback"}
            except LLMError as e:
                errors.append(f"{spec['provider']}/{spec['model']}: {e}")
                if "HTTP 429" in str(e) or "missing secret" in str(e):
                    break  # rate limited or no key: go to the next provider
                time.sleep(5)
    raise LLMError(" | ".join(errors))


def parse_json(text):
    """Extract the first JSON object from a model reply."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise LLMError("reply was not valid JSON")
