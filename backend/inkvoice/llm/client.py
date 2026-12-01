"""OpenAI 兼容接口异步客户端（支持 JSON 模式自动降级、思维链标签剥离与指数退避重试）。"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import re
import time
from typing import Any

from openai import APIConnectionError, APIError, APITimeoutError, AsyncOpenAI, BadRequestError, RateLimitError

logger = logging.getLogger("inkvoice.llm")
_LLM_LOG_STAGE: contextvars.ContextVar[str] = contextvars.ContextVar("inkvoice_llm_stage", default="")


@contextlib.contextmanager
def llm_stage(stage: str):
    """为当前异步上下文设置 LLM 日志阶段标签，便于追踪章节与片段。"""
    token = _LLM_LOG_STAGE.set(stage)
    try:
        yield
    finally:
        _LLM_LOG_STAGE.reset(token)

THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
RETRIABLE_400_HINTS = (
    "api key not valid",
    "invalid api key",
    "upstream",
    "channel",
    "quota",
    "overloaded",
    "temporarily",
    "try again",
)


TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _extract_complete_objects_from_array(text: str, arr_pos: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    in_str = False
    escape = False
    depth = 0
    obj_start = -1

    for i in range(arr_pos + 1, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            if depth == 0:
                obj_start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and obj_start != -1:
                    snippet = TRAILING_COMMA_RE.sub(r"\1", text[obj_start : i + 1])
                    try:
                        parsed = json.loads(snippet)
                        if isinstance(parsed, dict):
                            items.append(parsed)
                    except json.JSONDecodeError:
                        pass
                    obj_start = -1
        elif ch == "]" and depth == 0:
            break
    return items


def _salvage_truncated_array_object(text: str) -> dict[str, Any] | list[dict[str, Any]] | None:
    """当大模型因 max_tokens 截断未闭合 ]} 或 }} 时，抢救其中所有已经完整的 JSON 子对象或键值映射。"""
    key_match = re.search(r'"(lines|chapters|characters)"\s*:\s*\[', text)
    if key_match:
        key_name = key_match.group(1)
        items = _extract_complete_objects_from_array(text, key_match.end() - 1)
        if items:
            return {key_name: items}

    # 抢救顶层直接返回截断数组 `[ { ... }, { ...`
    arr_pos = text.find("[")
    if arr_pos != -1:
        items = _extract_complete_objects_from_array(text, arr_pos)
        if items:
            return items

    # 抢救截断的 `"assignments": { "chr_xxx": "voice_id", ...`
    assign_match = re.search(r'"assignments"\s*:\s*\{', text)
    if assign_match:
        body = text[assign_match.end() :]
        pairs = dict(re.findall(r'"([^"\\]+)"\s*:\s*"([^"\\]+)"', body))
        if pairs:
            return {"assignments": pairs}

    return None


def extract_json_payload(raw_text: str) -> Any:
    """从大模型文本输出中稳健提取 JSON 对象或数组。"""
    cleaned = THINK_BLOCK_RE.sub("", raw_text or "").strip()
    fence_match = FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    for candidate in (cleaned, TRAILING_COMMA_RE.sub(r"\1", cleaned)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

    # 尝试定位最外层 { ... } 或 [ ... ]（仅取先出现的最外层容器，避免把截断数组里的第一个对象误当整包解析）
    obj_start = cleaned.find("{")
    arr_start = cleaned.find("[")
    candidates: list[tuple[int, str, str]] = []
    if obj_start != -1 and (arr_start == -1 or obj_start < arr_start):
        candidates.append((obj_start, "{", "}"))
    elif arr_start != -1:
        candidates.append((arr_start, "[", "]"))

    for start, _open_ch, close_ch in candidates:
        end = cleaned.rfind(close_ch)
        if end > start:
            snippet = TRAILING_COMMA_RE.sub(r"\1", cleaned[start : end + 1])
            try:
                return json.loads(snippet)
            except json.JSONDecodeError:
                continue

    salvaged = _salvage_truncated_array_object(cleaned)
    if salvaged is not None:
        return salvaged

    raise ValueError(f"无法从模型输出解析有效 JSON，原始片段: {cleaned[:300]}")


def _parse_model_list(model_spec: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[,，\r\n]+", model_spec or "") if p.strip()]
    seen: set[str] = set()
    ordered: list[str] = []
    for item in parts:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def llm_kwargs_from_settings(
    settings: dict[str, Any],
    *,
    timeout: float | None = None,
) -> dict[str, Any]:
    raw_fallback = str(settings.get("llm_model_fallback", "true")).strip().lower()
    model_fallback = raw_fallback in ("1", "true", "yes", "on")
    raw_mode = str(settings.get("llm_fallback_mode", "sequential")).strip().lower()
    fallback_mode = raw_mode if raw_mode in ("sequential", "round_robin") else "sequential"
    raw_retries = settings.get("llm_max_retries")
    try:
        max_retries = max(0, min(10, int(raw_retries))) if raw_retries not in (None, "") else 3
    except (TypeError, ValueError):
        max_retries = 3
    eff_timeout = timeout if timeout is not None else max(
        60.0, float(settings.get("llm_timeout_seconds", "300") or "300")
    )
    return {
        "base_url": settings["llm_base_url"],
        "api_key": settings["llm_api_key"],
        "model": settings["llm_model"],
        "concurrency": int(settings.get("llm_concurrency", "4") or "4"),
        "json_mode": settings.get("llm_json_mode", "auto"),
        "timeout": eff_timeout,
        "model_fallback": model_fallback,
        "fallback_mode": fallback_mode,
        "max_retries": max_retries,
    }


class OpenAICompatibleClient:
    """通用 OpenAI 兼容 Chat Completions 异步封装，支持多模型顺延/轮询切换与重试。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        concurrency: int = 4,
        json_mode: str = "auto",
        timeout: float = 300.0,
        model_fallback: bool = True,
        fallback_mode: str = "sequential",
        max_retries: int | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("尚未配置 LLM API Key，请先在右上角「接口配置」中填写。")
        self.base_url = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
        self.api_key = api_key.strip()
        parsed_models = _parse_model_list(model)
        if not parsed_models:
            raise ValueError("尚未配置 LLM 模型名称，请先在右上角「接口配置」中填写。")
        self.model_fallback = bool(model_fallback)
        self.fallback_mode = fallback_mode if fallback_mode in ("sequential", "round_robin") else "sequential"
        self.models = parsed_models if self.model_fallback else parsed_models[:1]
        self.model = self.models[0]
        self.last_used_model = self.models[0]
        self.json_mode = json_mode or "auto"
        self.max_retries = max(0, int(max_retries)) if max_retries is not None else None
        self.semaphore = asyncio.Semaphore(max(1, int(concurrency)))
        self.client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=timeout,
        )

    @classmethod
    def from_settings(
        cls,
        settings: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> "OpenAICompatibleClient":
        return cls(**llm_kwargs_from_settings(settings, timeout=timeout))

    async def _request_model_once(
        self,
        *,
        current_model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        use_json_format: bool,
        attempt: int,
        max_attempts: int,
    ) -> Any:
        async with self.semaphore:
            stage = _LLM_LOG_STAGE.get()
            stage_prefix = f"[{stage}] " if stage else ""
            prompt_chars = len(system_prompt) + len(user_prompt)
            t0 = time.monotonic()
            logger.info(
                "%sLLM 请求 model=%s attempt=%d/%d prompt_chars=%d max_tokens=%d\n"
                "--- [发送给 AI · SYSTEM] ---\n%s\n"
                "--- [发送给 AI · USER] ---\n%s\n"
                "--- [发送结束] ---",
                stage_prefix,
                current_model,
                attempt + 1,
                max_attempts,
                prompt_chars,
                max_tokens,
                system_prompt,
                user_prompt,
            )
            kwargs: dict[str, Any] = {
                "model": current_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if use_json_format:
                kwargs["response_format"] = {"type": "json_object"}
            kwargs["stream"] = True

            stream = await self.client.chat.completions.create(**kwargs)
            parts: list[str] = []
            reasoning_parts: list[str] = []
            async for chunk in stream:
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if not delta:
                    continue
                piece = getattr(delta, "content", None)
                if piece:
                    parts.append(piece)
                r_piece = getattr(delta, "reasoning_content", None)
                if r_piece:
                    reasoning_parts.append(r_piece)
            content = "".join(parts)
            reasoning_text = "".join(reasoning_parts)
            if reasoning_text:
                logger.info("%s--- [AI 返回 · REASONING] ---\n%s\n--- [REASONING 结束] ---", stage_prefix, reasoning_text)
            if content:
                logger.info("%s--- [AI 返回 · CONTENT] ---\n%s\n--- [CONTENT 结束] ---", stage_prefix, content)
            if not content.strip():
                if reasoning_text:
                    try:
                        result = extract_json_payload(reasoning_text)
                        self.last_used_model = current_model
                        logger.info("%sLLM 从 reasoning_content 解析成功 model=%s", stage_prefix, current_model)
                        return result
                    except Exception:
                        pass
                raise ValueError(
                    f"模型返回空内容 (reasoning={len(reasoning_text)}字，可能与 json_object 模式或 max_tokens={max_tokens} 不兼容)"
                )
            result = extract_json_payload(content)
            self.last_used_model = current_model
            elapsed = time.monotonic() - t0
            r_chars = len(reasoning_text)
            logger.info(
                "%sLLM 响应成功 model=%s 耗时=%.1fs chars=%d reasoning=%d",
                stage_prefix,
                current_model,
                elapsed,
                len(content),
                r_chars,
            )
            return result

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> Any:
        last_err: Exception | None = None
        if self.max_retries is not None:
            max_attempts = max(1, 1 + self.max_retries)
        else:
            max_attempts = 4 if len(self.models) > 1 else 5

        if self.fallback_mode == "round_robin" and len(self.models) > 1:
            json_fmt_map = {m: (self.json_mode in ("auto", "json_object")) for m in self.models}
            dead_models: set[str] = set()
            for round_idx in range(max_attempts):
                had_rate_limit = False
                for current_model in self.models:
                    if current_model in dead_models:
                        continue
                    try:
                        return await self._request_model_once(
                            current_model=current_model,
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            use_json_format=json_fmt_map[current_model],
                            attempt=round_idx,
                            max_attempts=max_attempts,
                        )
                    except BadRequestError as exc:
                        msg = str(exc).lower()
                        logger.warning("LLM 400 错误 model=%s: %s", current_model, str(exc)[:200])
                        last_err = exc
                        if json_fmt_map[current_model] and ("response_format" in msg or "json_object" in msg or "json" in msg):
                            json_fmt_map[current_model] = False
                        elif not any(hint in msg for hint in RETRIABLE_400_HINTS):
                            dead_models.add(current_model)
                    except RateLimitError as exc:
                        last_err = exc
                        had_rate_limit = True
                        logger.warning("LLM 429 限流 model=%s round=%d/%d", current_model, round_idx + 1, max_attempts)
                    except (APIConnectionError, APITimeoutError, APIError, ValueError) as exc:
                        last_err = exc
                        logger.warning("LLM 请求异常 model=%s round=%d/%d: %s", current_model, round_idx + 1, max_attempts, str(exc)[:200])
                        if getattr(exc, "status_code", None) == 404:
                            dead_models.add(current_model)
                        elif "模型返回空内容" in str(exc) and json_fmt_map[current_model] and self.json_mode == "auto":
                            json_fmt_map[current_model] = False
                if len(dead_models) >= len(self.models):
                    break
                if round_idx < max_attempts - 1:
                    delay = min(40.0, 5.0 * (2**round_idx)) if had_rate_limit else 2.0 * (2**round_idx)
                    await asyncio.sleep(delay)
            raise RuntimeError(f"LLM 请求失败: {last_err}") from last_err

        for current_model in self.models:
            use_json_format = self.json_mode in ("auto", "json_object")
            for attempt in range(max_attempts):
                try:
                    return await self._request_model_once(
                        current_model=current_model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        use_json_format=use_json_format,
                        attempt=attempt,
                        max_attempts=max_attempts,
                    )
                except BadRequestError as exc:
                    msg = str(exc).lower()
                    logger.warning("LLM 400 错误 model=%s: %s", current_model, str(exc)[:200])
                    if use_json_format and ("response_format" in msg or "json_object" in msg or "json" in msg):
                        use_json_format = False
                        last_err = exc
                        continue
                    if any(hint in msg for hint in RETRIABLE_400_HINTS):
                        last_err = exc
                        if attempt < max_attempts - 1:
                            await asyncio.sleep(2.0 * (2**attempt))
                            continue
                        break
                    if len(self.models) > 1:
                        last_err = exc
                        break
                    raise
                except RateLimitError as exc:
                    last_err = exc
                    logger.warning("LLM 429 限流 model=%s attempt=%d/%d", current_model, attempt + 1, max_attempts)
                    if attempt == max_attempts - 1:
                        break
                    await asyncio.sleep(min(40.0, 5.0 * (2**attempt)))
                except (APIConnectionError, APITimeoutError, APIError, ValueError) as exc:
                    last_err = exc
                    logger.warning("LLM 请求异常 model=%s attempt=%d/%d: %s", current_model, attempt + 1, max_attempts, str(exc)[:200])
                    if "模型返回空内容" in str(exc) and use_json_format and self.json_mode == "auto":
                        use_json_format = False
                    if getattr(exc, "status_code", None) == 404 and len(self.models) > 1:
                        break
                    if attempt == max_attempts - 1:
                        break
                    await asyncio.sleep(2.0 * (2**attempt))

        raise RuntimeError(f"LLM 请求失败: {last_err}") from last_err

    async def test_connection(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        data = await self.chat_json(
            system_prompt="You are a connectivity test helper. Reply only with JSON.",
            user_prompt='Return {"ok": true, "greeting": "ready"}',
            temperature=0.0,
            max_tokens=100,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "model": self.last_used_model,
            "models": self.models,
            "base_url": self.base_url,
            "latency_ms": elapsed_ms,
            "echo": data,
        }
