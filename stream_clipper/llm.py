"""Multi-provider LLM scoring, hook/title/tag generation, and keyword emphasis extraction."""
import json
import os
import re
import time

from .config import NICHE_HINT, NICHE_SIGNAL_WEIGHT
from .media import log

KEYWORDS = [
    "haha", "lol", "lmao", "no way", "what the", "oh my god", "omg", "bro", "dude",
    "crazy", "insane", "fuck", "shit", "damn", "wtf", "let's go", "lets go",
    "are you kidding", "shut up", "what?", "holy", "clutch", "clip it",
]

HOOK_POOL = {
    "gaming": ["YOU WON'T BELIEVE THIS PLAY", "THIS WAS INSANE", "WAIT FOR THE REACTION", "HOW DID HE DO THAT?!", "CHAT WENT CRAZY"],
    "irl": ["THIS GOT OUT OF HAND", "NOBODY EXPECTED THIS", "WATCH WHAT HAPPENS NEXT", "HE CAN'T BE SERIOUS", "THIS WENT WRONG FAST"],
    "podcast": ["THIS TAKE IS WILD", "HE SAID WHAT?!", "NOBODY TALKS ABOUT THIS", "THIS CHANGES EVERYTHING", "LISTEN TO THIS"],
}


def keyword_score(text):
    t = text.lower()
    hits = sum(t.count(k) for k in KEYWORDS)
    return min(1.0, hits / 4 + t.count("!") / 6)


def fallback_hook(text, niche, idx=0):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.split()) >= 3]
    if sents:
        s = max(sents, key=lambda z: (("!" in z) + ("?" in z), -abs(len(z.split()) - 6)))
        return " ".join(s.split()[:8]).rstrip(".,")
    pool = HOOK_POOL.get(niche, ["WAIT FOR IT"])
    return pool[idx % len(pool)]


def _parse_json_reply(txt):
    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    return json.loads(txt)


def _call_gemini(system, prompt):
    import requests
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
    }
    for attempt in range(3):
        try:
            r = requests.post(url, json=payload, timeout=120)
            if r.status_code == 200:
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return _parse_json_reply(txt)
            if r.status_code == 429:
                time.sleep(8 * (attempt + 1))
                continue
            log(f"gemini {model} -> HTTP {r.status_code}: {r.text[:150]}")
            break
        except Exception as e:
            log("gemini error:", str(e)[:150])
            time.sleep(2)
    return None


def _call_openai_compat(url, key, model, system, prompt, label):
    import requests
    for attempt in range(3):
        try:
            r = requests.post(
                url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.3,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                },
                timeout=120,
            )
            if r.status_code == 200:
                return _parse_json_reply(r.json()["choices"][0]["message"]["content"])
            if r.status_code == 429:
                time.sleep(8 * (attempt + 1))
                continue
            log(f"{label} {model} -> HTTP {r.status_code}: {r.text[:150]}")
            break
        except Exception as e:
            log(f"{label} error:", str(e)[:150])
            time.sleep(2)
    return None


def _call_cohere(system, prompt):
    import requests
    key = os.getenv("COHERE_API_KEY")
    if not key:
        return None
    models = [os.getenv("COHERE_MODEL")] if os.getenv("COHERE_MODEL") else [
        "command-a-03-2025", "command-r-plus-08-2024", "command-r-08-2024"
    ]
    for m in models:
        for attempt in range(3):
            try:
                r = requests.post(
                    "https://api.cohere.com/v2/chat",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": m,
                        "temperature": 0.3,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    },
                    timeout=120,
                )
                if r.status_code == 200:
                    return _parse_json_reply(r.json()["message"]["content"][0]["text"])
                if r.status_code == 429:
                    time.sleep(10 * (attempt + 1))
                    continue
                log(f"cohere {m} -> HTTP {r.status_code}: {r.text[:150]}")
                break
            except Exception as e:
                log("cohere error:", str(e)[:150])
                time.sleep(3)
    return None


def llm_json(system, prompt):
    """Try available LLM providers in priority order: Gemini -> OpenAI -> Groq -> Cohere."""
    if os.getenv("GEMINI_API_KEY"):
        res = _call_gemini(system, prompt)
        if res is not None:
            return res
    if os.getenv("OPENAI_API_KEY"):
        res = _call_openai_compat(
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions"),
            os.environ["OPENAI_API_KEY"],
            os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            system,
            prompt,
            "openai",
        )
        if res is not None:
            return res
    if os.getenv("GROQ_API_KEY"):
        res = _call_openai_compat(
            "https://api.groq.com/openai/v1/chat/completions",
            os.environ["GROQ_API_KEY"],
            os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            system,
            prompt,
            "groq",
        )
        if res is not None:
            return res
    if os.getenv("COHERE_API_KEY"):
        return _call_cohere(system, prompt)
    return None


def rank_candidates(cands, cfg):
    """Score candidates via audio/chat + LLM + speech density + opening hook quality."""
    llm = None
    texts = [c for c in cands if len(c["text"].split()) >= 4]
    has_key = any(os.getenv(k) for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "COHERE_API_KEY"))
    if texts and has_key:
        items = [{"id": i, "text": c["text"][:800], "audio_energy": round(c["sig"] * 10, 1)} for i, c in enumerate(cands)]
        system = "You are an elite viral short-form video editor. Reply with strict JSON only."
        prompt = (
            f"Niche: {NICHE_HINT[cfg.niche]}.\nEach item is a candidate clip (transcript + audio energy 0-10). "
            "Score each 0-10 for viral retention: strong opening hook, funny/angry/shocking/clutch payoff, quotable lines. "
            "Penalize dead air, intros, or rambling. "
            "For each item write: hook (max 7 words, punchy curiosity/shock, no quotes or hashtags), "
            "title (max 60 chars), 3 hashtags, category (clutch|funny|rage|hot_take|story), "
            "and highlight_words (2-4 impactful words from the transcript to color-highlight in captions).\n"
            'Return ONLY: {"items":[{"id":0,"score":7.5,"hook":"...","title":"...","tags":["#a","#b","#c"],"category":"funny","highlight_words":["word1","word2"]}]}\n'
            f"Items: {json.dumps(items, ensure_ascii=False)}"
        )
        data = llm_json(system, prompt)
        if data and isinstance(data.get("items"), list):
            llm = {int(x["id"]): x for x in data["items"] if "id" in x}

    w = NICHE_SIGNAL_WEIGHT[cfg.niche]
    for i, c in enumerate(cands):
        x = (llm or {}).get(i)
        if x:
            c["final"] = w * c["sig"] + (1 - w) * min(10, max(0, float(x.get("score", 0)))) / 10
            c["hook"] = str(x.get("hook") or "").strip() or fallback_hook(c["text"], cfg.niche, i)
            c["title"] = str(x.get("title") or "").strip()
            c["tags"] = " ".join(x.get("tags") or [])
            c["category"] = str(x.get("category") or "")
            c["highlight_words"] = [str(hw) for hw in (x.get("highlight_words") or [])]
        else:
            c["final"] = 0.7 * c["sig"] + 0.3 * keyword_score(c["text"])
            c["hook"] = fallback_hook(c["text"], cfg.niche, i)
            c["title"], c["tags"], c["category"] = "", "", ""
            c["highlight_words"] = []

        words = c.get("words") or []
        nw = len(words)
        c["final"] += 0.08 * min(1.0, nw / max(c.get("dur", 30), 1) / 3.0)
        # Opening hook bonus: talking starts within first 1.5s
        if words and words[0]["s"] <= 1.5:
            c["final"] += 0.04
        if cfg.niche in ("podcast", "irl") and nw < 8:
            c["final"] *= 0.6
    return cands
