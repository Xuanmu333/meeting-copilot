"""Saved text-model connections and the public catalog shown in settings."""
import os
from urllib.parse import urlsplit

PROVIDERS = {
    "openai": ("OpenAI", "https://api.openai.com/v1"),
    "qwen": ("Qwen (Alibaba Bailian, Beijing)", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    "deepseek": ("DeepSeek", "https://api.deepseek.com"),
    "anthropic": ("Anthropic · Claude", "https://api.anthropic.com/v1"),
    "gemini": ("Google · Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "custom": ("Custom / company gateway", ""),
}
FIELDS = ("base_url", "model", "proxy", "api_key")


def connection(llm, provider):
    if provider not in PROVIDERS:
        raise ValueError("Choose a valid AI provider.")
    _, url = PROVIDERS[provider]
    source = llm if provider == llm.get("provider", "custom") else llm.get("profiles", {}).get(provider, {})
    return {"base_url": url or source.get("base_url", ""), "model": source.get("model", ""),
            "proxy": source.get("proxy", ""), "api_key": source.get("api_key", "")}


def apply_environment(llm):
    # Legacy LLM_* variables belong to the original gateway only.
    if "provider" not in llm:
        if llm.get("base_url", "").rstrip("/") == "https://your-gateway.example.com/v1":
            llm["base_url"] = ""
        if llm.get("model") == "your-model":
            llm["model"] = ""
        base_override = os.environ.get("LLM_BASE_URL", "").rstrip("/")
        if base_override and base_override != (llm.get("base_url") or "").rstrip("/"):
            llm.pop("api_key", None)
        for field in FIELDS:
            value = os.environ.get("LLM_" + field.upper())
            if value:
                llm[field] = value
        if not any(llm.get(field) for field in FIELDS) and not llm.get("profiles"):
            llm.update(connection(llm, "qwen"), provider="qwen")
    elif (llm["provider"] == "custom" and llm.get("base_url") and
          llm["base_url"].rstrip("/") == llm.get("legacy_env_url", "") and
          os.environ.get("LLM_BASE_URL", llm["base_url"]).rstrip("/") == llm["base_url"].rstrip("/")):
        if os.environ.get("LLM_API_KEY"):
            llm["api_key"] = os.environ["LLM_API_KEY"]


def select_connection(llm, draft):
    """Apply a selection to a private config (or a temporary copy for a preview)."""
    if "provider" not in llm:
        original_url = llm.get("base_url", "").rstrip("/")
        legacy = dict(llm)
        apply_environment(legacy)
        if "provider" in legacy:
            llm["provider"] = legacy["provider"]
        for field in ("base_url", "model", "proxy"):
            if field in legacy:
                llm[field] = legacy[field]
        if legacy.get("base_url", "").rstrip("/") != original_url:
            llm.pop("api_key", None)
        if "provider" not in llm:
            llm["legacy_env_url"] = legacy.get("base_url", "").rstrip("/")
    previous = llm.get("provider", "custom")
    provider = draft.get("provider", previous)
    if "provider" not in draft and "base_url" in draft and draft["base_url"] != llm.get("base_url"):
        provider = "custom"
    old = connection(llm, previous)
    selected = connection(llm, provider)
    base = str(draft.get("base_url", selected["base_url"])).strip().rstrip("/") if provider == "custom" else PROVIDERS[provider][1]
    if base:
        url = urlsplit(base)
        if url.scheme not in ("https", "http") or not url.hostname or url.username is not None or url.query or url.fragment:
            raise ValueError("Enter a valid HTTP(S) gateway URL. Put the API key in its own field.")
    if selected["base_url"].rstrip("/") != base:
        selected["api_key"] = ""
    selected["base_url"] = base
    for field in ("model", "proxy", "api_key"):
        if field in draft and (field != "api_key" or draft[field]):
            selected[field] = str(draft[field]).strip()
    profiles = llm.setdefault("profiles", {})
    if previous != provider:
        profiles[previous] = old
    profiles.pop(provider, None)
    llm.update(selected, provider=provider)


def public_catalog(llm):
    result = {}
    for provider, (label, _) in PROVIDERS.items():
        c = connection(llm, provider)
        result[provider] = {"label": label, "models": [], "model": c["model"], "base_url": c["base_url"],
                            "proxy": "" if "@" in c["proxy"] else c["proxy"], "has_proxy": bool(c["proxy"]),
                            "has_key": bool(c["api_key"])}
    return result
