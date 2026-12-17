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
            "HTTP-Referer": "https://hallogica9000.github.io/logos-forum/",
            # Without a User-Agent, Cloudflare in front of some APIs answers 403 (error 1010).
            "User-Agent": "logos-forum/1.0 (+https://github.com/Hallogica9000/logos-forum)",
            "Accept": "application/json",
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


def chat(provider, model, system, user, max_tokens, json_mode=False):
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
    if json_mode:
        # Ask for a JSON object; on OpenRouter this also makes openrouter/free pick a model that supports it.
        payload["response_format"] = {"type": "json_object"}
    if provider == "openrouter":
        # Route only to endpoints that honour response_format, and keep reasoning short
        # so that the answer itself fits in max_tokens.
        payload["provider"] = {"require_parameters": True}
        payload["reasoning"] = {"effort": "low", "exclude": True}
    data = _post(cfg["url"], key, payload)
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise LLMError(f"unexpected response: {str(data)[:300]}")
    if not text.strip():
        finish = data["choices"][0].get("finish_reason")
        raise LLMError(f"empty reply from {data.get('model', model)} (finish_reason={finish})")
    return text, data.get("model", model), data.get("usage", {})


def chat_with_fallback(profile, system, user, max_tokens, expect_json=False, require_key=None):
    """Try the agent's own model, then its fallback. Returns dict with text/model/provider/usage/errors.
    With expect_json, a reply that is not a JSON object counts as a failure and the next attempt is tried;
    the parsed object is returned under "json"."""
    errors = []
    for slot in ("model", "fallback"):
        spec = profile.get(slot)
        if not spec:
            continue
        for attempt in range(2):
            try:
                text, used, usage = chat(spec["provider"], spec["model"], system, user, max_tokens,
                                         json_mode=expect_json)
                parsed = None
                if expect_json:
                    try:
                        parsed = parse_json(text, require_key)
                    except LLMError as pe:
                        raise LLMError(f"reply from {used}: {pe}: {text[:300]!r}")
                    if not isinstance(parsed, dict) or (require_key and not parsed.get(require_key)):
                        raise LLMError(f"reply from {used} has no {require_key!r}: {text[:300]!r}")
                return {"text": text, "json": parsed, "model": used, "provider": spec["provider"],
                        "usage": usage, "errors": errors, "used_fallback": slot == "fallback"}
            except LLMError as e:
                errors.append(f"{spec['provider']}/{spec['model']}: {e}")
                if "HTTP 429" in str(e) or "missing secret" in str(e):
                    break  # rate limited or no key: go to the next provider
                time.sleep(3)
    raise LLMError(" | ".join(errors))


def parse_json(text, require_key=None):
    """Extract the JSON object from a model reply. Some models write their reasoning first, so every
    complete top-level object is collected and the last one (with require_key, if given) is returned."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole
    except json.JSONDecodeError:
        pass
    found, pos, cut = [], text.find("{"), False
    while pos != -1:
        depth, in_str, esc, end = 0, False, False, -1
        for i in range(pos, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end == -1:
            cut = True
            break
        try:
            obj = json.loads(text[pos:end + 1])
            if isinstance(obj, dict):
                found.append(obj)
            pos = text.find("{", end + 1)
        except json.JSONDecodeError:
            pos = text.find("{", pos + 1)
    good = [o for o in found if not require_key or o.get(require_key)]
    if good:
        return good[-1]
    if cut:
        raise LLMError("reply was cut off before the end of the JSON")
    if found:
        return found[-1]
    raise LLMError("reply was not valid JSON")
