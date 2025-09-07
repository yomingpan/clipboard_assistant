from __future__ import annotations
import os
import json
from typing import Any, Dict

class OpenAIClient:
    """
    Provider-aware client with a Dummy fallback.
    Supports: dummy | openai | openai_compatible | groq | ollama | together

    For real calls we try to use the OpenAI python SDK with base_url overrides.
    If openai is not installed, we fallback to plain requests.
    """
    def __init__(self, api_config: Dict[str, Any]):
        self.provider = (api_config or {}).get("provider", "dummy")
        self.model = (api_config or {}).get("model", "gpt-4o-mini")
        self.api_key = (api_config or {}).get("api_key", "") or os.environ.get("LLM_API_KEY", "")
        self.base_url = (api_config or {}).get("base_url", "") or self._infer_base_url(self.provider)
        self.extra_headers = (api_config or {}).get("extra_headers", {}) or {}

        # runtime flags
        self._openai = None  # lazy-loaded openai client

    # --- Public API ---
    def generate(self, prompt: str) -> str:
        # Dummy path
        if self.provider == "dummy":
            return self._dummy_generate(prompt)

        # Real path: prefer OpenAI SDK, else requests
        try:
            return self._generate_via_openai_sdk(prompt)
        except Exception as sdk_err:
            try:
                return self._generate_via_requests(prompt)
            except Exception as req_err:
                return f"[錯誤] 取得回應失敗（{self.provider}）：{sdk_err or req_err}"

    # --- Implementations ---
    def _dummy_generate(self, prompt: str) -> str:
        p = (prompt or "").strip().lower()
        if ("摘要" in prompt) or ("總結" in prompt) or ("summarize" in p):
            content = prompt[-1200:]
            lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
            out = []
            for ln in lines[:5]:
                out.append(f"- {ln[:160]}{'…' if len(ln) > 160 else ''}")
            return "\n".join(out) if out else "- （無法從內容生成摘要，請提供更多文字）"
        if ("改寫" in prompt) or ("重寫" in prompt) or ("rewrite" in p):
            parts = prompt.split("\n\n", 1)
            return parts[1].strip() if len(parts) > 1 else prompt
        return f"（Dummy 回應）\n{prompt}"

    def _generate_via_openai_sdk(self, prompt: str) -> str:
        # Lazy import
        if self._openai is None:
            from openai import OpenAI
            self._openai = OpenAI(api_key=self._resolve_api_key(),
                                  base_url=self.base_url if self.base_url else None,
                                  default_headers=self._headers())

        # Use chat.completions API (OpenAI-compatible shape)
        resp = self._openai.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": "You are a concise assistant."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
        )
        # normalize content
        try:
            return resp.choices[0].message.content.strip()
        except Exception:
            return json.dumps(resp.model_dump(), ensure_ascii=False)

    def _generate_via_requests(self, prompt: str) -> str:
        import requests
        url = self._chat_completions_url()
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._resolve_api_key()}",
        }
        headers.update(self._headers())
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You are a concise assistant."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        r = requests.post(url, headers=headers, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        # Try OpenAI-compatible extraction
        try:
            return data["choices"][0]["message"]["content"].strip()
        except Exception:
            # Some providers use "choices[0].text"
            if "choices" in data and data["choices"]:
                ch0 = data["choices"][0]
                if isinstance(ch0, dict) and "text" in ch0:
                    return str(ch0["text"]).strip()
            return json.dumps(data, ensure_ascii=False)

    # --- Helpers ---
    def _infer_base_url(self, provider: str) -> str:
        if provider == "groq":
            # Groq OpenAI-compatible base
            return "https://api.groq.com/openai/v1"
        if provider == "ollama":
            # Local Llama via Ollama
            return "http://localhost:11434/v1"
        if provider == "together":
            return "https://api.together.xyz/v1"
        # openai or generic openai_compatible -> None (use SDK default or config)
        return ""

    def _chat_completions_url(self) -> str:
        base = self.base_url or "https://api.openai.com/v1"
        if base.endswith("/"):
            base = base[:-1]
        return f"{base}/chat/completions"

    def _resolve_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        # provider-specific env fallbacks
        if self.provider == "groq":
            return os.environ.get("GROQ_API_KEY", "") or ""
        if self.provider == "together":
            return os.environ.get("TOGETHER_API_KEY", "") or ""
        if self.provider == "ollama":
            # some clients require a token; Ollama ignores the token, but keep placeholder
            return os.environ.get("OLLAMA_API_KEY", "ollama")
        # default
        return os.environ.get("OPENAI_API_KEY", "") or ""

    def _headers(self) -> Dict[str, str]:
        # Merge extra headers and provider hints if needed
        headers = {}
        headers.update(self.extra_headers or {})
        return headers
