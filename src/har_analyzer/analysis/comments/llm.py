"""Minimal client for llama.cpp's ``llama-server`` (``/health`` and ``/completion``), stdlib only."""

import json
import math
import socket
import urllib.error
import urllib.request


class LLMUnavailable(RuntimeError):
    """The server cannot be reached – the run stops instead of storing an error per comment."""


class LLMError(RuntimeError):
    """One request failed (HTTP error, timeout); stored as an ``error`` rating."""


class LlamaClient:
    def __init__(self, cfg: dict):
        self.url = cfg["url"].rstrip("/")
        self.timeout = cfg["timeout_s"]
        self.body = {"temperature": cfg["temperature"], "n_predict": cfg["n_predict"],
                     "cache_prompt": True}
        if cfg.get("grammar") and cfg.get("scoring", "argmax") == "argmax":
            self.body["grammar"] = cfg["grammar"]

    def _request(self, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if data else "GET",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise LLMError(f"HTTP {exc.code}: {detail}") from None
        except (socket.timeout, TimeoutError):
            raise LLMError(f"timeout after {self.timeout}s") from None
        except (urllib.error.URLError, ConnectionError) as exc:
            raise LLMUnavailable(f"{self.url} not reachable: {getattr(exc, 'reason', exc)}") from None

    def health(self) -> None:
        try:
            status = self._request("/health").get("status")
        except LLMError as exc:          # 503 while the model is still loading
            raise LLMUnavailable(f"llama-server at {self.url} is not ready ({exc})") from None
        if status not in ("ok", None):
            raise LLMUnavailable(f"llama-server at {self.url} reports status {status!r}")

    def complete(self, prompt: str) -> str:
        return self._request("/completion", {"prompt": prompt, **self.body}).get("content", "")

    def first_token_probs(self, prompt: str, n_probs: int) -> dict[str, float]:
        """Probabilities of the most likely first answer tokens (no grammar: the model's own view)."""
        body = {"prompt": prompt, "n_predict": 1, "temperature": 0, "n_probs": n_probs, "cache_prompt": True}
        steps = self._request("/completion", body).get("completion_probabilities") or []
        if not steps:
            raise LLMError("server returned no token probabilities (n_probs unsupported?)")
        first = steps[0]
        if "top_logprobs" in first:                  # llama.cpp >= b4500
            return {t["token"]: math.exp(t["logprob"]) for t in first["top_logprobs"]}
        return {t["tok_str"]: t["prob"] for t in first.get("probs", [])}
