"""DeepSeek API client, model catalog, pricing, and CLI integration (stdlib-only).

Verified against https://api-docs.deepseek.com/ (Nov 2026):
- OpenAI-compatible Chat Completions: POST https://api.deepseek.com/chat/completions
- Anthropic-compatible Messages API:  https://api.deepseek.com/anthropic
- Models: `deepseek-flash` (DeepSeek-V4.1-Flash-1017, 1M ctx, 384K max out, Vision)
          `deepseek-v4-pro` (DeepSeek-V4-Pro-0813, 1M ctx, 384K max out)
- Legacy aliases accepted by DeepSeek: `deepseek-chat`, `deepseek-reasoner`, `deepseek-v4-flash`.
- Thinking mode is enabled by default (`thinking: {"type": "enabled"|"disabled"}`,
  `reasoning_effort: "none"|"low"|"high"|"max"`). When `tools` is present, assistant
  `reasoning_content` MUST be echoed back on subsequent turns or the API returns HTTP 400.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .constants import AOS_DIR_NAME, configure_utf8_output
from .sync import read_config
from .ui import Card, badge_info, badge_pass, bold, cyan, dim, green, yellow

DEEPSEEK_OPENAI_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_ANTHROPIC_BASE_URL = "https://api.deepseek.com/anthropic"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
VALID_REASONING_EFFORTS = ("none", "low", "high", "max")


@dataclass(frozen=True)
class DeepSeekModelSpec:
    """Official DeepSeek model metadata and per-1M-token USD pricing."""

    id: str
    version: str
    context_length: int
    max_output: int
    vision: bool
    thinking_default: bool
    # USD per 1M tokens: (cache_hit, cache_miss, output)
    pricing_peak: Tuple[float, float, float]
    pricing_off_peak: Tuple[float, float, float]
    concurrency_limit: int
    aliases: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "context_length": self.context_length,
            "max_output": self.max_output,
            "vision": self.vision,
            "thinking_default": self.thinking_default,
            "pricing_peak_per_1m_usd": {
                "cache_hit": self.pricing_peak[0],
                "cache_miss": self.pricing_peak[1],
                "output": self.pricing_peak[2],
            },
            "pricing_off_peak_per_1m_usd": {
                "cache_hit": self.pricing_off_peak[0],
                "cache_miss": self.pricing_off_peak[1],
                "output": self.pricing_off_peak[2],
            },
            "concurrency_limit": self.concurrency_limit,
            "aliases": list(self.aliases),
            "base_url_openai": DEEPSEEK_OPENAI_BASE_URL,
            "base_url_anthropic": DEEPSEEK_ANTHROPIC_BASE_URL,
        }


DEEPSEEK_MODELS: Dict[str, DeepSeekModelSpec] = {
    "deepseek-flash": DeepSeekModelSpec(
        id="deepseek-flash",
        version="DeepSeek-V4.1-Flash-1017",
        context_length=1_000_000,
        max_output=393_216,  # 384K
        vision=True,
        thinking_default=True,
        pricing_peak=(0.006, 0.30, 1.20),
        pricing_off_peak=(0.003, 0.15, 0.60),
        concurrency_limit=2500,
        aliases=("deepseek-v4-flash", "deepseek-v4-flash-vision-exp", "deepseek-chat"),
    ),
    "deepseek-v4-pro": DeepSeekModelSpec(
        id="deepseek-v4-pro",
        version="DeepSeek-V4-Pro-0813",
        context_length=1_000_000,
        max_output=393_216,  # 384K
        vision=False,
        thinking_default=True,
        pricing_peak=(0.044, 1.32, 3.96),
        pricing_off_peak=(0.022, 0.66, 1.98),
        concurrency_limit=500,
        aliases=("deepseek-reasoner",),
    ),
}

_ALIAS_TO_CANONICAL: Dict[str, str] = {
    alias: spec.id for spec in DEEPSEEK_MODELS.values() for alias in (spec.id, *spec.aliases)
}


def resolve_deepseek_model(model: Optional[str]) -> DeepSeekModelSpec:
    """Resolve a canonical or legacy DeepSeek model name to its official spec."""
    key = (model or DEFAULT_DEEPSEEK_MODEL).strip().lower()
    canonical = _ALIAS_TO_CANONICAL.get(key)
    if canonical is not None:
        return DEEPSEEK_MODELS[canonical]
    if "pro" in key or "reasoner" in key:
        return DEEPSEEK_MODELS["deepseek-v4-pro"]
    if "deepseek" in key:
        return DEEPSEEK_MODELS["deepseek-flash"]
    valid = ", ".join(sorted(DEEPSEEK_MODELS))
    raise ValueError(f"Modelo DeepSeek desconocido: {model!r}. Usa uno de: {valid}")


def is_deepseek_peak_utc(when: Optional[dt.datetime] = None) -> bool:
    """DeepSeek peak hours: Mon-Fri 01:00-04:00 and 06:00-10:00 UTC (off-peak is 50% cheaper)."""
    now = when.astimezone(dt.timezone.utc) if when is not None else dt.datetime.now(dt.timezone.utc)
    if now.weekday() >= 5:  # Saturday / Sunday
        return False
    h = now.hour
    return (1 <= h < 4) or (6 <= h < 10)


def estimate_deepseek_cost_usd(
    model: str,
    prompt_cache_miss_tokens: int,
    prompt_cache_hit_tokens: int,
    completion_tokens: int,
    *,
    peak: Optional[bool] = None,
) -> float:
    """Estimate USD cost for a DeepSeek turn using official peak/off-peak per-1M rates."""
    spec = resolve_deepseek_model(model)
    use_peak = is_deepseek_peak_utc() if peak is None else peak
    hit_r, miss_r, out_r = spec.pricing_peak if use_peak else spec.pricing_off_peak
    return (
        max(0, prompt_cache_hit_tokens) * hit_r
        + max(0, prompt_cache_miss_tokens) * miss_r
        + max(0, completion_tokens) * out_r
    ) / 1_000_000.0


@dataclass
class DeepSeekUsage:
    """Parsed usage block from DeepSeek Chat Completions response."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    prompt_cache_hit_tokens: int = 0
    prompt_cache_miss_tokens: int = 0
    reasoning_tokens: int = 0
    estimated_cost_usd: float = 0.0

    @classmethod
    def from_raw(cls, raw: Optional[Dict[str, Any]], model: str) -> "DeepSeekUsage":
        if not isinstance(raw, dict):
            return cls()
        prompt_tok = int(raw.get("prompt_tokens") or 0)
        comp_tok = int(raw.get("completion_tokens") or 0)
        total_tok = int(raw.get("total_tokens") or (prompt_tok + comp_tok))
        details = raw.get("prompt_tokens_details") or {}
        hit = int(raw.get("prompt_cache_hit_tokens") or details.get("cached_tokens") or 0)
        miss = int(raw.get("prompt_cache_miss_tokens") or max(0, prompt_tok - hit))
        comp_details = raw.get("completion_tokens_details") or {}
        reasoning = int(comp_details.get("reasoning_tokens") or 0)
        cost = estimate_deepseek_cost_usd(model, miss, hit, comp_tok)
        return cls(
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            total_tokens=total_tok,
            prompt_cache_hit_tokens=hit,
            prompt_cache_miss_tokens=miss,
            reasoning_tokens=reasoning,
            estimated_cost_usd=round(cost, 8),
        )


@dataclass
class DeepSeekResponse:
    """Normalized DeepSeek Chat Completion response."""

    id: str
    model: str
    content: str
    reasoning_content: Optional[str] = None
    finish_reason: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    usage: DeepSeekUsage = field(default_factory=DeepSeekUsage)
    raw: Dict[str, Any] = field(default_factory=dict)

    def as_assistant_message(self, include_reasoning: bool = True) -> Dict[str, Any]:
        """Build the assistant message dict for multi-turn continuation.

        DeepSeek requires `reasoning_content` to be passed back on every assistant turn
        whenever `tools` are supplied in thinking mode (otherwise HTTP 400).
        """
        msg: Dict[str, Any] = {"role": "assistant", "content": self.content}
        if include_reasoning and self.reasoning_content is not None:
            msg["reasoning_content"] = self.reasoning_content
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        return msg

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "model": self.model,
            "content": self.content,
            "reasoning_content": self.reasoning_content,
            "finish_reason": self.finish_reason,
            "tool_calls": self.tool_calls,
            "usage": asdict(self.usage),
        }


class DeepSeekAPIError(RuntimeError):
    """Raised when the DeepSeek API returns an HTTP or transport error."""

    def __init__(self, message: str, status_code: Optional[int] = None, body: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


def build_chat_payload(
    messages: Sequence[Dict[str, Any]],
    *,
    model: str = DEFAULT_DEEPSEEK_MODEL,
    thinking: Optional[bool] = None,
    reasoning_effort: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    top_p: Optional[float] = None,
    tools: Optional[Sequence[Dict[str, Any]]] = None,
    tool_choice: Optional[Any] = None,
    response_format: Optional[Dict[str, Any]] = None,
    stream: bool = False,
) -> Dict[str, Any]:
    """Build and validate a DeepSeek `/chat/completions` JSON payload."""
    if not messages:
        raise ValueError("`messages` debe contener al menos un mensaje.")

    spec = resolve_deepseek_model(model)
    effort = reasoning_effort.lower() if reasoning_effort is not None else None
    if effort is not None and effort not in VALID_REASONING_EFFORTS:
        raise ValueError(f"reasoning_effort inválido ({reasoning_effort!r}); usa {', '.join(VALID_REASONING_EFFORTS)}")

    thinking_on = (effort != "none") if thinking is None else bool(thinking)

    # Official DeepSeek constraint: required/named tool_choice returns 400 in thinking mode
    if thinking_on and tool_choice is not None:
        if tool_choice == "required" or isinstance(tool_choice, dict):
            raise ValueError(
                "DeepSeek no soporta `tool_choice='required'` ni tool específica en modo thinking; "
                "usa `thinking=False` o `reasoning_effort='none'`."
            )

    payload: Dict[str, Any] = {
        "model": spec.id,
        "messages": list(messages),
    }

    if thinking is not None:
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
    if effort is not None:
        payload["reasoning_effort"] = effort
    if max_tokens is not None:
        if max_tokens < 1 or max_tokens > spec.max_output:
            raise ValueError(f"max_tokens debe estar entre 1 y {spec.max_output} para {spec.id}")
        payload["max_tokens"] = int(max_tokens)
    if temperature is not None and not thinking_on:
        payload["temperature"] = float(temperature)
    if top_p is not None:
        payload["top_p"] = float(top_p)
    if tools:
        payload["tools"] = list(tools)
    if tool_choice is not None:
        payload["tool_choice"] = tool_choice
    if response_format is not None:
        payload["response_format"] = response_format
    if stream:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}

    return payload


def load_deepseek_config(project_root: Optional[Path] = None) -> Dict[str, Any]:
    """Read optional `deepseek` config block from `.aos/config.json` + env vars."""
    cfg: Dict[str, Any] = {}
    if project_root is not None:
        try:
            raw = read_config(project_root).get("deepseek")
            if isinstance(raw, dict):
                cfg = dict(raw)
        except (ValueError, OSError):
            cfg = {}
    return {
        "model": os.environ.get("DEEPSEEK_MODEL") or cfg.get("model") or DEFAULT_DEEPSEEK_MODEL,
        "base_url": (os.environ.get("DEEPSEEK_BASE_URL") or cfg.get("base_url") or DEEPSEEK_OPENAI_BASE_URL).rstrip("/"),
        "reasoning_effort": cfg.get("reasoning_effort"),
    }


def claude_code_deepseek_env(
    model: str = DEFAULT_DEEPSEEK_MODEL,
    api_key: Optional[str] = None,
    timeout_ms: int = 600_000,
) -> Dict[str, str]:
    """Environment variables to run Claude Code against DeepSeek's Anthropic-compatible endpoint."""
    spec = resolve_deepseek_model(model)
    return {
        "ANTHROPIC_BASE_URL": DEEPSEEK_ANTHROPIC_BASE_URL,
        "ANTHROPIC_AUTH_TOKEN": api_key or "${DEEPSEEK_API_KEY}",
        "ANTHROPIC_MODEL": spec.id,
        "ANTHROPIC_SMALL_FAST_MODEL": "deepseek-flash",
        "API_TIMEOUT_MS": str(timeout_ms),
    }


class DeepSeekClient:
    """Minimal stdlib-only HTTP client for the DeepSeek API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = DEEPSEEK_OPENAI_BASE_URL,
        timeout: float = 120.0,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)

    def _require_key(self) -> str:
        if not self.api_key:
            raise DeepSeekAPIError(
                "Falta DEEPSEEK_API_KEY en el entorno. Exporta `DEEPSEEK_API_KEY` antes de llamar a la API."
            )
        return self.api_key

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        key = self._require_key()
        url = f"{self.base_url}/{path.lstrip('/')}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise DeepSeekAPIError(
                f"DeepSeek API HTTP {exc.code}: {body[:300] or exc.reason}",
                status_code=exc.code,
                body=body,
            ) from exc
        except urllib.error.URLError as exc:
            raise DeepSeekAPIError(f"No se pudo conectar con DeepSeek API ({url}): {exc.reason}") from exc

        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except ValueError as exc:
            raise DeepSeekAPIError(f"Respuesta JSON inválida de DeepSeek API: {exc}") from exc

    def list_models(self) -> List[Dict[str, Any]]:
        """Call `GET /models`."""
        data = self._request_json("GET", "/models")
        items = data.get("data")
        return items if isinstance(items, list) else []

    def get_balance(self) -> Dict[str, Any]:
        """Call `GET /user/balance`."""
        return self._request_json("GET", "/user/balance")

    def chat(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        model: str = DEFAULT_DEEPSEEK_MODEL,
        thinking: Optional[bool] = None,
        reasoning_effort: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        top_p: Optional[float] = None,
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        tool_choice: Optional[Any] = None,
        response_format: Optional[Dict[str, Any]] = None,
    ) -> DeepSeekResponse:
        """Call `POST /chat/completions` and return a normalized `DeepSeekResponse`."""
        payload = build_chat_payload(
            messages,
            model=model,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            tools=tools,
            tool_choice=tool_choice,
            response_format=response_format,
            stream=False,
        )
        raw = self._request_json("POST", "/chat/completions", payload=payload)
        choices = raw.get("choices") or []
        first = choices[0] if choices else {}
        msg = first.get("message") or {}
        used_model = str(raw.get("model") or payload["model"])
        return DeepSeekResponse(
            id=str(raw.get("id") or ""),
            model=used_model,
            content=str(msg.get("content") or ""),
            reasoning_content=msg.get("reasoning_content"),
            finish_reason=str(first.get("finish_reason") or ""),
            tool_calls=list(msg.get("tool_calls") or []),
            usage=DeepSeekUsage.from_raw(raw.get("usage"), used_model),
            raw=raw,
        )


def _record_usage_log(project_root: Path, resp: DeepSeekResponse) -> None:
    """Append one compact JSONL line to `.aos/.cache/deepseek_usage.jsonl` if `.aos/` exists."""
    aos_dir = project_root / AOS_DIR_NAME
    if not aos_dir.exists():
        return
    try:
        cache_dir = aos_dir / ".cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
            "id": resp.id,
            "model": resp.model,
            "usage": asdict(resp.usage),
        }
        with (cache_dir / "deepseek_usage.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def run_deepseek_models(live: bool = False, as_json: bool = False) -> int:
    """CLI handler for `aos deepseek models`."""
    configure_utf8_output()
    if live:
        client = DeepSeekClient()
        items = client.list_models()
        if as_json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
            return 0
        card = Card("DeepSeek · Modelos (live)", DEEPSEEK_OPENAI_BASE_URL)
        for item in items:
            card.line(f"  {badge_pass('LIVE')} {bold(str(item.get('id', '?')))} {dim(str(item.get('owned_by', '')))}")
        print(card.render())
        return 0

    catalog = [spec.to_dict() for spec in DEEPSEEK_MODELS.values()]
    if as_json:
        print(json.dumps(catalog, ensure_ascii=False, indent=2))
        return 0

    peak = is_deepseek_peak_utc()
    card = Card("DeepSeek · Modelos", "tarifa actual: " + ("PEAK" if peak else "OFF-PEAK (-50%)"))
    card.field("OpenAI URL", cyan(DEEPSEEK_OPENAI_BASE_URL))
    card.field("Anthropic URL", cyan(DEEPSEEK_ANTHROPIC_BASE_URL))
    card.empty()
    for spec in DEEPSEEK_MODELS.values():
        hit_r, miss_r, out_r = spec.pricing_peak if peak else spec.pricing_off_peak
        vision_txt = green("vision") if spec.vision else dim("sin vision")
        card.line(
            f"  {badge_info(spec.id)}  {bold(spec.version)} · ctx 1M · out 384K · {vision_txt}"
        )
        card.line(
            f"      1M tok: hit ${hit_r:.3f} · miss ${miss_r:.2f} · out ${out_r:.2f} · aliases: {', '.join(spec.aliases)}"
        )
    print(card.render())
    return 0


def run_deepseek_balance(as_json: bool = False) -> int:
    """CLI handler for `aos deepseek balance`."""
    configure_utf8_output()
    client = DeepSeekClient()
    data = client.get_balance()
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    card = Card("DeepSeek · Balance", DEEPSEEK_OPENAI_BASE_URL)
    card.field("Disponible", green("sí") if data.get("is_available") else yellow("no"))
    for info in data.get("balance_infos") or []:
        cur = info.get("currency", "USD")
        tot = info.get("total_balance", "0")
        granted = info.get("granted_balance", "0")
        topped = info.get("topped_up_balance", "0")
        card.line(f"  · {bold(cur)}: total {tot} (recargado {topped}, otorgado {granted})")
    print(card.render())
    return 0


def run_deepseek_env(model: str = DEFAULT_DEEPSEEK_MODEL, as_json: bool = False) -> int:
    """CLI handler for `aos deepseek env` (Claude Code via Anthropic-compatible endpoint)."""
    configure_utf8_output()
    env_map = claude_code_deepseek_env(model=model)
    if as_json:
        print(json.dumps(env_map, ensure_ascii=False, indent=2))
        return 0
    for k, v in env_map.items():
        print(f'export {k}="{v}"')
    return 0


def run_deepseek_chat(
    project_root: Path,
    prompt: str,
    *,
    model: Optional[str] = None,
    system: Optional[str] = None,
    thinking: Optional[bool] = None,
    reasoning_effort: Optional[str] = None,
    max_tokens: Optional[int] = None,
    with_context: bool = False,
    show_reasoning: bool = False,
    as_json: bool = False,
) -> int:
    """CLI handler for `aos deepseek chat`."""
    configure_utf8_output()
    root = project_root.resolve()
    cfg = load_deepseek_config(root)
    chosen_model = model or cfg["model"]
    chosen_effort = reasoning_effort if reasoning_effort is not None else cfg.get("reasoning_effort")

    messages: List[Dict[str, Any]] = []
    sys_parts: List[str] = []
    if system:
        sys_parts.append(system)
    if with_context:
        from .rag import format_context_markdown, search_context

        ctx = search_context(root, query=prompt, limit=4, fast=True, max_tokens=600)
        if ctx.results:
            sys_parts.append("Contexto relevante de `.aos/`:\n" + format_context_markdown(ctx))
    if sys_parts:
        messages.append({"role": "system", "content": "\n\n".join(sys_parts)})
    messages.append({"role": "user", "content": prompt})

    client = DeepSeekClient(base_url=cfg["base_url"])
    resp = client.chat(
        messages,
        model=chosen_model,
        thinking=thinking,
        reasoning_effort=chosen_effort,
        max_tokens=max_tokens,
    )
    _record_usage_log(root, resp)

    if as_json:
        print(json.dumps(resp.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if show_reasoning and resp.reasoning_content:
        print(dim("--- reasoning ---"))
        print(dim(resp.reasoning_content))
        print(dim("-----------------"))
    print(resp.content)
    u = resp.usage
    print(
        dim(
            f"\n[{resp.model} · in={u.prompt_tokens} (hit={u.prompt_cache_hit_tokens}) "
            f"out={u.completion_tokens} think={u.reasoning_tokens} · ~${u.estimated_cost_usd:.6f}]"
        )
    )
    return 0
