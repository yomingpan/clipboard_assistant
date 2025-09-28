from __future__ import annotations
import os
import json
import logging
from typing import Any, Dict, Optional

try:
    from typing import TypedDict  # py39+
except Exception:  # pragma: no cover
    TypedDict = dict  # type: ignore

logger = logging.getLogger("clipboard_assistant.api")
if not logger.handlers:
    _lvl = os.environ.get("LLM_LOG_LEVEL", "WARNING").upper()
    logging.basicConfig(level=getattr(logging, _lvl, logging.WARNING))


class OpenAIClient:
    """
    Provider-aware client with a Dummy fallback.
    Supports: dummy | openai | openai_compatible | groq | ollama | together

    For real calls we try to use the OpenAI python SDK with base_url overrides.
    If openai is not installed, we fallback to plain requests.

    Improvements for better provider support and debugging:
    - Clear errors with provider/base_url context
    - Configurable timeout and retries
    - Safe, optional debug logging
    - OpenAI-compatible JSON extraction with fallbacks
    """

    def __init__(self, api_config: Dict[str, Any]):
        cfg = api_config or {}
        self.provider = cfg.get("provider", "dummy")
        self.model = cfg.get("model", "gpt-4o-mini")
        self.api_key = cfg.get("api_key", "") or os.environ.get("LLM_API_KEY", "")
        self.base_url = cfg.get("base_url", "") or self._infer_base_url(self.provider)
        self.extra_headers = cfg.get("extra_headers", {}) or {}
        self.timeout = float(cfg.get("timeout", 60))
        self.max_retries = int(cfg.get("max_retries", 2))
        # TLS / certificates
        self.ca_cert: Optional[str] = cfg.get("ca_cert") or cfg.get("cert") or None
        self.client_cert: Optional[str] = cfg.get("client_cert") or None
        self.client_key: Optional[str] = cfg.get("client_key") or None
        self.insecure_skip_verify: bool = bool(cfg.get("insecure_skip_verify", False))

        # runtime flags
        self._openai = None  # lazy-loaded openai client
        self._session = None  # lazy requests session with retries

        # quick validation hints
        if self.provider == "openai_compatible" and not self.base_url:
            logger.warning("provider=openai_compatible but base_url is empty; set a valid base_url in config.yaml")

    # --- Public API ---
    def generate(self, prompt: str) -> str:
        # Dummy path
        if self.provider == "dummy":
            return self._dummy_generate(prompt)

        # Real path: prefer OpenAI SDK, else requests
        sdk_err: Optional[Exception] = None
        try:
            return self._generate_via_openai_sdk(prompt)
        except Exception as e:  # SDK not installed or provider not fully compatible
            sdk_err = e
            logger.debug("SDK path failed: %s", _short_error(e))

        try:
            return self._generate_via_requests(prompt)
        except Exception as req_err:
            logger.debug("Requests path failed: %s", _short_error(req_err))
            # Consolidated error message for UI
            prov = self.provider or "unknown"
            base = self.base_url or "(default)"
            return (
                f"[Error] Generation failed.\n"
                f"- provider: {prov}\n- base_url: {base}\n- model: {self.model}\n"
                f"- sdk_error: {sdk_err!r}\n- http_error: {req_err!r}"
            )

    # --- Implementations ---
    def _dummy_generate(self, prompt: str) -> str:
        p = (prompt or "").strip().lower()
        if ("summarize" in p) or ("summary" in p):
            content = prompt[-1200:]
            lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
            out = []
            for ln in lines[:5]:
                trunc = (ln[:160] + " …") if len(ln) > 160 else ln
                out.append(f"- {trunc}")
            return "\n".join(out) if out else "- (no content to summarize)"
        if ("rewrite" in p) or ("paraphrase" in p):
            parts = prompt.split("\n\n", 1)
            return parts[1].strip() if len(parts) > 1 else prompt
        return f"(Dummy reply)\n{prompt}"

    def _generate_via_openai_sdk(self, prompt: str) -> str:
        # Lazy import
        if self._openai is None:
            from openai import OpenAI
            # Configure httpx client for custom TLS if needed
            http_client = None
            try:
                if self.ca_cert or self.client_cert or self.insecure_skip_verify:
                    import httpx
                    verify = False if self.insecure_skip_verify else (self.ca_cert or True)
                    cert = None
                    if self.client_cert and self.client_key:
                        cert = (self.client_cert, self.client_key)
                    elif self.client_cert and not self.client_key:
                        cert = self.client_cert
                    http_client = httpx.Client(verify=verify, cert=cert, timeout=self.timeout)
            except Exception:
                http_client = None
            self._openai = OpenAI(
                api_key=self._resolve_api_key(),
                base_url=self.base_url if self.base_url else None,
                default_headers=self._headers(),
                http_client=http_client,
            )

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

    def _get_session(self):
        if self._session is not None:
            return self._session
        import requests
        from requests.adapters import HTTPAdapter
        try:
            from urllib3.util.retry import Retry
        except Exception:  # minimal fallback if urllib3 Retry import path differs
            from urllib3 import Retry  # type: ignore

        retry = Retry(
            total=self.max_retries,
            read=self.max_retries,
            connect=self.max_retries,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["POST"],
            raise_on_status=False,
        )
        sess = requests.Session()
        sess.headers.update({"Accept": "application/json"})
        adapter = HTTPAdapter(max_retries=retry)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
        self._session = sess
        return self._session

    def _generate_via_requests(self, prompt: str) -> str:
        sess = self._get_session()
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

        redacted_headers = dict(headers)
        if "Authorization" in redacted_headers:
            redacted_headers["Authorization"] = "Bearer ****"
        logger.debug("POST %s headers=%s payload_keys=%s", url, redacted_headers, list(payload.keys()))

        r = sess.post(
            url,
            headers=headers,
            json=payload,
            timeout=self.timeout,
            verify=self._verify_param(),
            cert=self._client_cert_param(),
        )
        status = r.status_code
        text = r.text
        try:
            r.raise_for_status()
        except Exception as http_err:
            snippet = text[:400].replace("\n", " ") if isinstance(text, str) else str(text)[:400]
            raise RuntimeError(f"HTTP {status} at {url}: {snippet}") from http_err

        data = r.json()
        # Try OpenAI-compatible extraction
        try:
            return data["choices"][0]["message"]["content"].strip()
        except Exception:
            # Some providers use "choices[0].text"
            if isinstance(data, dict) and data.get("choices"):
                ch0 = data["choices"][0]
                if isinstance(ch0, dict) and "text" in ch0:
                    return str(ch0["text"]).strip()
            # Fallback: return raw json for debugging
            return json.dumps(data, ensure_ascii=False)

    def test_connection(self) -> tuple[bool, str]:
        """Lightweight connectivity/auth check without altering state.
        Returns (ok, message).
        """
        if self.provider == "dummy":
            return True, "Dummy provider active"

        sess = self._get_session()
        base = self.base_url or "https://api.openai.com/v1"
        if base.endswith("/"):
            base = base[:-1]
        models_url = f"{base}/models"

        headers = {
            "Authorization": f"Bearer {self._resolve_api_key()}",
            "Accept": "application/json",
        }
        headers.update(self._headers())

        try:
            r = sess.get(
                models_url,
                headers=headers,
                timeout=min(self.timeout, 15),
                verify=self._verify_param(),
                cert=self._client_cert_param(),
            )
            if r.status_code == 200:
                try:
                    data = r.json()
                    count = len(data.get("data", [])) if isinstance(data, dict) else 0
                    return True, f"GET /models OK · {count} models"
                except Exception:
                    return True, "GET /models OK"
            else:
                # Fallback to a tiny chat call for OpenAI-compatible servers
                prompt = "Respond with 'pong' only."
                url = self._chat_completions_url()
                payload = {
                    "model": self.model,
                    "messages": [
                        {"role": "user", "content": "ping"},
                    ],
                    "temperature": 0.0,
                }
                rr = sess.post(
                    url,
                    headers={**headers, "Content-Type": "application/json"},
                    json=payload,
                    timeout=min(self.timeout, 20),
                    verify=self._verify_param(),
                    cert=self._client_cert_param(),
                )
                if rr.status_code == 200:
                    try:
                        j = rr.json()
                        content = j.get("choices", [{}])[0].get("message", {}).get("content", "")
                        if isinstance(content, str) and content:
                            return True, "chat/completions OK"
                    except Exception:
                        pass
                    return True, "chat/completions OK (unparsed)"
                else:
                    return False, f"HTTP {r.status_code} at /models · HTTP {rr.status_code} at /chat/completions"
        except Exception as e:
            return False, _short_error(e)

    def list_models(self) -> list[str]:
        """Return a best-effort list of model ids from the provider.
        Uses GET /models if available; returns [] on failure.
        """
        if self.provider == "dummy":
            return [self.model]
        try:
            sess = self._get_session()
            base = self.base_url or "https://api.openai.com/v1"
            if base.endswith("/"):
                base = base[:-1]
            url = f"{base}/models"
            headers = {"Authorization": f"Bearer {self._resolve_api_key()}", "Accept": "application/json"}
            headers.update(self._headers())
            r = sess.get(
                url,
                headers=headers,
                timeout=min(self.timeout, 15),
                verify=self._verify_param(),
                cert=self._client_cert_param(),
            )
            if r.status_code != 200:
                return []
            data = r.json()
            items = data.get("data", []) if isinstance(data, dict) else []
            out: list[str] = []
            for it in items:
                if isinstance(it, dict) and isinstance(it.get("id"), str):
                    out.append(it["id"])
            return out
        except Exception:
            return []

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

    def _verify_param(self):
        # For requests verify parameter: False (skip), path, or True
        if self.insecure_skip_verify:
            return False
        return self.ca_cert or True

    def _client_cert_param(self):
        # For requests cert parameter: (cert, key) tuple or single path or None
        if self.client_cert and self.client_key:
            return (self.client_cert, self.client_key)
        if self.client_cert:
            return self.client_cert
        return None


def _short_error(e: BaseException) -> str:
    msg = f"{type(e).__name__}: {e}"
    return (msg[:300] + " …") if len(msg) > 300 else msg
