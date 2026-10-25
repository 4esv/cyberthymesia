"""DeepSeek client (OpenAI-compatible). Key is read at runtime from
~/.pi/agent/auth.json and is never printed, logged or written."""
import json, os, random, time, urllib.request, urllib.error

BASE = "https://api.deepseek.com"
MODEL = "deepseek-flash"  # cheapest chat model per GET /models + pricing page; see DATA.md
# USD per 1M tokens, https://api-docs.deepseek.com/quick_start/pricing (fetched 2026-10-24)
PRICE = {
    "peak":    {"hit": 0.006, "miss": 0.30, "out": 1.20},
    "offpeak": {"hit": 0.003, "miss": 0.15, "out": 0.60},
}

_key = None
def _api_key():
    global _key
    if _key is None:
        p = os.path.expanduser("~/.pi/agent/auth.json")
        _key = json.load(open(p))["deepseek"]["key"]
    return _key

def cost(u, tier="peak"):
    p = PRICE[tier]
    miss = u["prompt"] - u["cached"]
    return (u["cached"] * p["hit"] + miss * p["miss"] + u["completion"] * p["out"]) / 1e6

def _post(path, body, retries=10):
    data = json.dumps(body).encode()
    delay = 2.0
    for attempt in range(retries):
        req = urllib.request.Request(BASE + path, data, {
            "Authorization": "Bearer " + _api_key(), "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                ra = e.headers.get("Retry-After")
                time.sleep(float(ra) if ra and ra.replace(".", "").isdigit() else delay + random.random())
                delay = min(delay * 2, 60)
                continue
            raise RuntimeError(f"HTTP {e.code}: {e.read()[:300]!r}")  # body has no key
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries - 1:
                time.sleep(delay + random.random()); delay = min(delay * 2, 60); continue
            raise

def chat(messages, tools=None, temperature=0.7, max_tokens=1024):
    """Returns (message_dict, usage_dict). Thinking is disabled (non-thinking mode)."""
    body = {"model": MODEL, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "thinking": {"type": "disabled"}}
    if tools:
        body["tools"] = tools
    r = _post("/chat/completions", body)
    u = r.get("usage", {})
    usage = {"prompt": u.get("prompt_tokens", 0),
             "cached": u.get("prompt_cache_hit_tokens", 0) or u.get("prompt_tokens_details", {}).get("cached_tokens", 0),
             "completion": u.get("completion_tokens", 0)}
    return r["choices"][0]["message"], usage
