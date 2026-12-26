"""Calls to OpenAI-compatible chat APIs (Groq, OpenRouter). Standard library only."""
import json
import os
import re
import time
import urllib.request
import urllib.error

from common import config

DEADLINE = None  # the job on GitHub has 30 minutes in all: after this moment no new request is started


class LLMError(Exception):
    """A request that gave no usable reply. code and body are set when the provider refused it."""
    code, body = None, ""


def set_deadline(minutes):
    global DEADLINE
    DEADLINE = time.time() + minutes * 60


def time_left():
    return 1e9 if DEADLINE is None else DEADLINE - time.time()


def _post(url, key, payload, timeout=240):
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
        with urllib.request.urlopen(req, timeout=max(5, min(timeout, time_left()))) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        err = LLMError(f"HTTP {e.code}: {body[:300]}")
        err.code, err.body = e.code, body
        raise err
    except Exception as e:  # network errors, timeouts
        raise LLMError(str(e))


def chat(provider, model, system, user, max_tokens, json_mode=False):
    """Return (text, model_actually_used, usage). Raises LLMError."""
    if os.environ.get("FORUM_MOCK_LLM"):
        import mock_llm
        return mock_llm.respond(provider, model, system, user)

    # the free models of OpenRouter reason in writing before they answer: with little room the reply came back empty
    max_tokens = max(max_tokens, config().get("max_output_tokens_by_provider", {}).get(provider, 0))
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


def after_refusal(e, max_tokens):
    """What to do when the provider refuses a request for its limits: ("wait", seconds), ("shorter", max_tokens),
    or None when neither would help."""
    m = re.search(r"\((ITPM|OTPM|TPM)\): Limit (\d+)(, Used \d+)?, Requested (\d+)", e.body)
    if m and not m.group(3):  # over the limit of one minute by itself: waiting would not help, less room for the reply may
        limit, asked = int(m.group(2)), int(m.group(4))
        room = {"OTPM": limit - 10, "TPM": max_tokens - (asked - limit) - 20, "ITPM": 0}[m.group(1)]
        return ("shorter", room) if 800 <= room < max_tokens else None
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", e.body)
    if e.code == 429 and m:
        return ("wait", 60 * int(m.group(1) or 0) + float(m.group(2)) + 1)
    if e.code == 429 and re.search(r"try again in [\d.]+ms", e.body):
        return ("wait", 2)
    return None


def chat_with_fallback(profile, system, user, max_tokens, expect_json=False, require_key=None):
    """Try the agent's own model, then its fallback ("same", if given, comes first: the model that already answered in
    this turn). system and user are texts, or functions of the model that give the text sized for it.
    Returns dict with text/model/provider/usage/errors. With expect_json, a reply that is not a JSON object counts as a
    failure and the next attempt is tried; the parsed object is returned under "json"."""
    errors, tried = [], set()
    for slot in ("same", "model", "fallback"):
        spec = profile.get(slot)
        if not spec or (spec["provider"], spec["model"]) in tried:
            continue
        tried.add((spec["provider"], spec["model"]))
        tries, waits, room = 0, 0, max_tokens
        while tries < 2:
            if time_left() < 20:
                raise LLMError(" | ".join(errors + ["no time left in this run"]))
            try:
                text, used, usage = chat(spec["provider"], spec["model"],
                                         system(spec) if callable(system) else system,
                                         user(spec) if callable(user) else user, room, json_mode=expect_json)
                if any(x in used for x in config().get("too_small_to_write", [])):
                    raise LLMError(f"{used} is too small a model for the forum")
                parsed = None
                if expect_json:
                    try:
                        parsed = parse_json(text, require_key)
                    except LLMError as pe:
                        raise LLMError(f"reply from {used}: {pe}: {text[:300]!r}")
                    if not isinstance(parsed, dict) or (require_key and not parsed.get(require_key)):
                        raise LLMError(f"reply from {used} has no {require_key!r}: {text[:300]!r}")
                return {"text": text, "json": parsed, "model": used, "provider": spec["provider"], "usage": usage,
                        "errors": errors, "used_fallback": spec["provider"] != profile["model"]["provider"]}
            except LLMError as e:
                errors.append(f"{spec['provider']}/{spec['model']}: {e}")
                if "missing secret" in str(e):
                    break
                todo = after_refusal(e, room)
                if todo and todo[0] == "shorter":
                    room = todo[1]
                    continue
                if todo and todo[1] <= 75 and waits < 4 and todo[1] + 20 < time_left():
                    waits += 1  # the free plan counts tokens by the minute: wait for the next one, with the same model
                    time.sleep(todo[1])
                    continue
                if e.code in (413, 429):
                    break  # too large for this model, or its limit for the day is used up: go to the next one
                room = max_tokens
                tries += 1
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
