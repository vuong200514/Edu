"""Model clients with an injected, session-bound tool dispatcher."""
from __future__ import annotations
import asyncio, copy, json, shutil, tempfile, time
from pathlib import Path
from typing import Any
import httpx
import os
DEFAULT_OPENAI_BASE_URL = os.getenv('OPENAI_BASE_URL', '')
ANTHROPIC_DEFAULT_BASE_URL = 'https://api.anthropic.com'
KINGOFAPI_DEFAULT_BASE_URL = 'https://kingofapi.store/v1'
KINGOFAPI_REASONING_EFFORT = os.getenv('KINGOFAPI_REASONING_EFFORT','').strip()
from . import gemini_models, progress
from .pricing import add_price, finish_price
from .report_summary import final_spec, finish_only, finish_turn

def _mask_secret(secret: str) -> str:
    s = (secret or "").strip()
    if not s:
        return "(trống)"
    if len(s) <= 10:
        return "•" * len(s)
    return f"{s[:6]}{'•' * 8}{s[-4:]}"


class _ToolCalls:
    """Handle public metadata at the model boundary, before MCP validation."""

    def __init__(self, invoke, emit, api_key, specs):
        self._invoke = invoke
        self._emit = emit
        self._key = api_key
        self._annotated = {t['name'] for t in specs if 'progress' not in t['inputSchema'].get('properties', {})}

    async def _step(self, step_id, label, status):
        if not label or (self._key and self._key in label):
            return False
        await _safe_emit(self._emit, 'thinking_step', dict(
            step_id=step_id, label=label, status=status, public=True,
        ))
        return True

    async def wire(self, kind, data):
        """Expose transport diagnostics without replaying model input or output to the browser."""
        if not self._emit or kind != 'wire_log' or data.get('status') != 'OK':
            return
        request = data['request_body']
        response = data['response_body']
        # A gateway may echo arbitrary headers or return private model-specific fields.
        usage = {k: v for k, v in response.get('usage', {}).items() if k.endswith('tokens') and type(v) is int}
        item = dict(data, request_body=dict(model=request['model'], tools_count=len(request['tools']),
                                            messages_count=len(request['messages'])),
                    response_body=dict(usage=usage), response_headers={})
        if not self._key or self._key not in json.dumps(item, ensure_ascii=False):
            await _safe_emit(self._emit, kind, item)

    async def preview(self, name, fragment):
        if name not in self._annotated:
            return False
        item = progress.intent(fragment)
        if not item:
            return False
        return await self._step('model', item['label'], 'running')

    async def __call__(self, name, arguments, number):
        # Only the outer schema was extended. run_tool.arguments belongs to the real tool.
        args = arguments.copy() if isinstance(arguments, dict) else arguments
        value = args.pop('progress', None) if isinstance(args, dict) and name in self._annotated else None
        label = progress.clean(value)
        step_id = f'mcp_{number}'
        await self._step(step_id, label, 'running')
        status = 'error'
        try:
            step = await self._invoke(name, args, number)
            data = step.get('structured')
            denied = isinstance(data, dict) and data.get('status') == 'ACCESS_DENIED'
            if not step.get('is_error') and not denied:
                status = 'done'
            return step
        finally:
            await self._step(step_id, label, status)

    async def finish(self, calls, steps, usage, **options):
        decision = finish_turn(calls, steps, usage, **options)
        if decision and not usage.get('finish_failed') and 'finish' in self._annotated:
            # A successful finish has exactly one validated object. Keep its label out of usage.
            body = calls[0][1]
            if isinstance(body, str):
                body = json.loads(body)
            await self._step('finish', progress.clean(body.get('progress')), 'done')
        return decision


async def _safe_emit(emit: Any, event_type: str, data: dict[str, Any]) -> None:
    if emit is None:
        return
    try:
        res = emit(event_type, data)
        if asyncio.iscoroutine(res):
            await res
    except Exception:
        pass


def _strip_additional_properties(schema: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in schema.items() if k != "additionalProperties"}
    if "properties" in out and isinstance(out["properties"], dict):
        out["properties"] = {
            pk: (_strip_additional_properties(pv) if isinstance(pv, dict) else pv)
            for pk, pv in out["properties"].items()
        }
    return out


# ==============================================================================
# LIVE CLOUD LLM RUNNERS (GEMINI 2.5 & OPENAI GPT-4o)
# ==============================================================================
async def _run_live_gemini_loop(
    *,
    invoke: _ToolCalls,
    compact: Any,
    packet_store: Any,
    trace_id: str,
    tool_specs: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    api_key: str,
    model_name: str,
    emit: Any = None,
    scope_note: str = "",
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    from google import genai
    from google.genai import types

    # No retries here: gemini_models moves on to another model, or waits when there is none.
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
        timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1)))
    func_decls = []
    for t in tool_specs:
        clean_schema = _strip_additional_properties(copy.deepcopy(t["inputSchema"]))
        if clean_schema.get("properties"):
            func_decls.append(
                types.FunctionDeclaration(
                    name=t["name"],
                    description=t["description"],
                    parameters_json_schema=clean_schema,
                )
            )
        else:
            func_decls.append(
                types.FunctionDeclaration(name=t["name"], description=t["description"])
            )

    contents: list[types.Content] = []
    recent_hist = history
    for h in recent_hist:
        role = "user" if h["role"] == "user" else "model"
        txt = str(h["content"] or "")
        contents.append(types.Content(role=role, parts=[types.Part.from_text(text=txt)]))
    cur_u = user_message
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=cur_u)]))

    cfg = types.GenerateContentConfig(
        system_instruction=scope_note,
        tools=[types.Tool(function_declarations=func_decls)],
        temperature=0.1,
    )

    steps: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}

    def record_usage(resp):
        if resp.usage_metadata:
            usage_totals["prompt_tokens"] += int(resp.usage_metadata.prompt_token_count or 0)
            usage_totals["completion_tokens"] += int(resp.usage_metadata.candidates_token_count or 0)
            usage_totals["cached_tokens"] += int(getattr(resp.usage_metadata, "cached_content_token_count", 0) or 0)

    for step_idx in range(1, 9):
        last = finish_only(step_idx, usage_totals)
        usage_totals['model_calls'] = usage_totals.get('model_calls', 0) + 1
        if last:
            cfg.system_instruction = scope_note + '\n' + final_spec(tool_specs, steps)[0]['description']
        cfg.tool_config = types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
            mode='ANY', allowed_function_names=['finish'] if last else None))
        resp = await gemini_models.generate(client, api_key, model_name, contents=contents, config=cfg)
        record_usage(resp)

        cand = resp.candidates[0]
        fcalls = [p.function_call for p in (cand.content.parts or []) if p.function_call] if cand.content else []
        decision = await invoke.finish([(fc.name, dict(fc.args or {})) for fc in fcalls], steps, usage_totals, last=last, truncated=str(cand.finish_reason).endswith('MAX_TOKENS'))
        if decision is False:
            continue
        if decision is not None:
            return decision
        contents.append(cand.content)

        tool_response_parts = []
        for fc in fcalls:
            args_dict = dict(fc.args) if fc.args else {}
            step_res = await invoke(fc.name, args_dict, len(steps) + 1)
            steps.append(step_res)
            try:
                parsed_out = json.loads(compact(step_res, history=steps[:-1]))
            except Exception:
                parsed_out = {"isError": True, "error": "Invalid tool response"}
            tool_response_parts.append(
                types.Part.from_function_response(name=fc.name, response={"result": parsed_out})
            )
        contents.append(types.Content(role="user", parts=tool_response_parts))


async def _run_live_openai_loop(
    *,
    invoke: _ToolCalls,
    compact: Any,
    packet_store: Any,
    trace_id: str,
    tool_specs: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    api_key: str,
    model_name: str,
    base_url: str,
    emit: Any = None,
    scope_note: str = "",
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key, base_url=base_url or None)
    oai_tools = [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["inputSchema"],
            },
        }
        for t in tool_specs
    ]
    messages: list[dict[str, Any]] = [{"role": "system", "content": scope_note}]
    recent_hist = history
    for h in recent_hist:
        txt = str(h["content"] or "")
        messages.append({"role": h["role"], "content": txt})
    cur_u = user_message
    messages.append({"role": "user", "content": cur_u})

    steps: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}

    def record_usage(resp):
        if not resp.usage:
            usage_totals['price_unavailable'] = True
            return
        if resp.usage:
            add_price(usage_totals, model_name, int(resp.usage.prompt_tokens or 0),
                      int(resp.usage.completion_tokens or 0),
                      int(getattr(getattr(resp.usage, 'prompt_tokens_details', None), 'cached_tokens', 0) or 0))
            usage_totals["prompt_tokens"] += int(resp.usage.prompt_tokens or 0)
            usage_totals["completion_tokens"] += int(resp.usage.completion_tokens or 0)
            usage_totals["cached_tokens"] += int(getattr(getattr(resp.usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0)

    for number in range(1, 9):
        last = finish_only(number, usage_totals)
        usage_totals['model_calls'] = usage_totals.get('model_calls', 0) + 1
        resp = await client.chat.completions.create(
            model=model_name,
            messages=messages,
            tools=final_spec(oai_tools, steps) if last else oai_tools,
            tool_choice='required',
            temperature=0.1,
        )
        record_usage(resp)

        msg = resp.choices[0].message
        decision = await invoke.finish([(t.function.name, t.function.arguments) for t in msg.tool_calls or []], steps, usage_totals, last=last, truncated=resp.choices[0].finish_reason == 'length')
        if decision is False:
            continue
        if decision is not None:
            return decision

        messages.append(msg.model_dump(exclude_none=True))
        for tc in msg.tool_calls:
            args_dict = json.loads(tc.function.arguments or "{}")
            step_res = await invoke(tc.function.name, args_dict, len(steps) + 1)
            steps.append(step_res)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": compact(step_res, history=steps[:-1]),
            })


async def _run_live_kingofapi_loop(
    *,
    invoke: _ToolCalls,
    compact: Any,
    packet_store: Any,
    trace_id: str,
    scope_note: str,
    system_prompt: str = "",
    tool_specs: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    api_key: str,
    model_name: str,
    base_url: str,
    emit: Any = None,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    """
    Direct OpenAI-compatible HTTP client for `kingofapi.store` (and `api.kingofapi.store` VN direct).
    - Uses Dynamic Schema-Pruned System Prompt + Anthropic/Claude Prompt Caching (`cache_control: ephemeral`) with safe auto-fallback.
    - Supplies verified scope and lets the model request MCP data when needed.
    """
    clean_base = (base_url or KINGOFAPI_DEFAULT_BASE_URL).strip().rstrip("/")
    if not clean_base.endswith("/v1"):
        clean_base = f"{clean_base}/v1"
    endpoint_url = f"{clean_base}/chat/completions"

    active_sys_prompt = system_prompt or ''
    use_prompt_cache = "claude" in (model_name or "").lower()
    use_stream_options = True
    use_reasoning_effort = bool(KINGOFAPI_REASONING_EFFORT)

    def _build_oai_tools(with_cache: bool) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["inputSchema"],
                },
            }
            for t in tool_specs
        ]

    # Optimal 2-Breakpoint Cache Layout (strictly <= 2 ephemeral breakpoints -> zero proxy collision, zero 1-use tool write tax!):
    #   BP1: `system[-1]` (`tools` + `active_sys_prompt` + `scope_note` — Anthropic caches prefix `tools -> system` in 1 BP!)
    #   BP2: Committed history tail (`messages[history_tail_idx]` ONLY when `len(history) >= 2`) — reused across R1->R2 AND Turn N->N+1!
    #   NEVER put `cache_control` on ephemeral `tool` results (they are discarded after the turn -> paying +25% cache_write for 0 reads!).
    session_scope_ctx = (scope_note or "").strip()
    use_history_cache_bp = use_prompt_cache

    def _build_sys_message(with_cache: bool) -> dict[str, Any]:
        full_sys = f"{active_sys_prompt}\n\n{session_scope_ctx}" if session_scope_ctx else active_sys_prompt
        if with_cache:
            return {
                "role": "system",
                "content": [
                    {
                        "type": "text",
                        "text": full_sys,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
            }
        return {"role": "system", "content": full_sys}

    def _prepare_cached_messages(base_msgs: list[dict[str, Any]], with_hist_bp: bool, hist_tail_idx: int) -> list[dict[str, Any]]:
        """Places BP2 strictly on the committed history tail (reused across all rounds & next turns; NEVER on 1-use tool results!)."""
        snap = [dict(m) for m in base_msgs]
        if not with_hist_bp or hist_tail_idx < 1 or hist_tail_idx >= len(snap):
            return snap
        target = snap[hist_tail_idx]
        if target.get("role") in ("user", "assistant") and isinstance(target.get("content"), str) and target["content"]:
            target["content"] = [{"type": "text", "text": target["content"], "cache_control": {"type": "ephemeral"}}]
        return snap

    oai_tools = _build_oai_tools(use_prompt_cache)
    messages: list[dict[str, Any]] = [_build_sys_message(use_prompt_cache)]
    hist_msgs = [{'role': h['role'], 'content': h['content']} for h in history]
    messages.extend(hist_msgs)
    history_tail_idx = (len(messages) - 1) if len(hist_msgs) >= 2 else -1

    messages.append({"role": "user", "content": user_message})

    steps: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cache_write_tokens": 0}
    masked_key = _mask_secret(api_key)

    real_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    safe_req_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {masked_key} (chỉ giữ trong RAM phiên này)",
    }

    timeout_cfg = httpx.Timeout(connect=12.0, read=75.0, write=15.0, pool=10.0)

    async with httpx.AsyncClient(timeout=timeout_cfg) as http_client:
        for round_idx in range(1, 9):
            last = finish_only(round_idx, usage_totals)
            req_body: dict[str, Any] = {
                "model": model_name,
                "messages": _prepare_cached_messages(messages, use_history_cache_bp, history_tail_idx),
                "temperature": 0.15,
                "max_tokens": 2048,
                "stream": True,
            }
            if use_reasoning_effort:
                req_body["reasoning_effort"] = KINGOFAPI_REASONING_EFFORT
            if use_stream_options:
                req_body["stream_options"] = {"include_usage": True}
            req_body['tools'] = final_spec(oai_tools, steps) if last else oai_tools
            req_body['tool_choice'] = 'required'
            ttft_ms: float | None = None
            try:
                while True:
                    usage_totals['model_calls'] = usage_totals.get('model_calls', 0) + 1
                    t0 = time.perf_counter()
                    async with http_client.stream("POST", endpoint_url, headers=real_headers, json=req_body) as resp:
                        resp_status = resp.status_code
                        resp_headers = dict(resp.headers)
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if resp_status >= 400 or "text/event-stream" not in ctype:
                            raw_bytes = await resp.aread()
                            raw_text = raw_bytes.decode("utf-8", errors="replace")
                            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                            try:
                                resp_json = json.loads(raw_text)
                            except Exception:
                                resp_json = {"raw_text": raw_text[:2000]}
                        else:
                            content_parts: list[str] = []
                            announced = set()
                            tc_accum: dict[int, dict[str, Any]] = {}
                            finish_reason_acc = ""
                            usage_acc: dict[str, Any] = {}
                            model_acc = model_name

                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                data_str = line[5:].strip()
                                if not data_str or data_str == "[DONE]":
                                    continue
                                try:
                                    chunk = json.loads(data_str)
                                except Exception:
                                    continue
                                if chunk.get("model"):
                                    model_acc = chunk["model"]
                                if isinstance(chunk.get("usage"), dict):
                                    usage_acc.update({k: v for k, v in chunk["usage"].items() if v is not None})
                                ch_list = chunk.get("choices") or []
                                if not ch_list:
                                    continue
                                c0 = ch_list[0]
                                if c0.get("finish_reason"):
                                    finish_reason_acc = c0["finish_reason"]
                                delta = c0.get("delta") or {}

                                if delta.get("tool_calls"):
                                    if ttft_ms is None:
                                        ttft_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                                    for tc_d in delta["tool_calls"]:
                                        idx_tc = int(tc_d.get("index", 0))
                                        if idx_tc not in tc_accum:
                                            tc_accum[idx_tc] = {
                                                "id": tc_d.get("id") or f"call_{round_idx}_{idx_tc}",
                                                "type": "function",
                                                "function": {"name": "", "arguments": ""},
                                            }
                                        if tc_d.get("id"):
                                            tc_accum[idx_tc]["id"] = tc_d["id"]
                                        fn_d = tc_d.get("function") or {}
                                        if fn_d.get("name"):
                                            tc_accum[idx_tc]["function"]["name"] += fn_d["name"]
                                        if fn_d.get("arguments"):
                                            tc_accum[idx_tc]["function"]["arguments"] += fn_d["arguments"]
                                            fn = tc_accum[idx_tc]['function']
                                            if (idx_tc not in announced and fn['name']
                                                    and await invoke.preview(fn['name'], fn['arguments'])):
                                                announced.add(idx_tc)

                                c_tok = delta.get("content") or ""
                                if c_tok:
                                    if ttft_ms is None:
                                        ttft_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                                    content_parts.append(c_tok)

                            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                            rebuilt_msg: dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
                            if tc_accum:
                                rebuilt_msg["tool_calls"] = [tc_accum[i] for i in sorted(tc_accum)]
                            resp_json = {
                                "model": model_acc,
                                "streamed": True,
                                "ttft_ms": ttft_ms,
                                "choices": [{"index": 0, "message": rebuilt_msg, "finish_reason": finish_reason_acc or ("tool_calls" if tc_accum else "stop")}],
                                "usage": usage_acc,
                            }

                    if resp_status not in (400, 422):
                        break
                    # Disable unsupported options in the same order on each retry.
                    if use_history_cache_bp or use_reasoning_effort:
                        use_history_cache_bp = False
                        use_reasoning_effort = False
                        req_body.pop('reasoning_effort', None)
                    elif use_prompt_cache or use_stream_options:
                        use_prompt_cache = False
                        use_stream_options = False
                        messages[0] = _build_sys_message(False)
                        req_body.pop('stream_options', None)
                    else:
                        break
                    req_body['messages'] = list(messages)
            except Exception as exc:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                err_msg = f"Lỗi kết nối tới `{endpoint_url}`: {exc}"
                packet_store.add_packet(
                    trace_id=trace_id,
                    direction="Host Core → KingOfAPI LLM",
                    layer="T1_TO_LLM",
                    protocol="HTTPS POST SSE",
                    endpoint=endpoint_url,
                    status="ERROR",
                    http_status=0,
                    duration_ms=elapsed_ms,
                    headers=safe_req_headers,
                    payload={"request_body": req_body, "error": str(exc)},
                    summary=err_msg,
                )
                await _safe_emit(emit, "wire_log", {
                    "stage": f"LLM Vòng {round_idx} (Network Error)",
                    "direction": f"Host Core → {endpoint_url}",
                    "protocol": "HTTPS POST SSE",
                    "endpoint": endpoint_url,
                    "status": "ERROR",
                    "http_status": 0,
                    "duration_ms": elapsed_ms,
                    "summary": err_msg,
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "processing": [
                        f"Gửi POST (stream=true) tới {endpoint_url} với model `{model_name}`.",
                        f"Lỗi mạng / timeout sau {elapsed_ms}ms. Thử đổi host `api.kingofapi.store/v1` ↔ `kingofapi.store/v1`.",
                    ],
                    "response_headers": {},
                    "response_body": {"error": str(exc)},
                })
                return f"❌ {err_msg}\n\n💡 Bạn có thể thử đổi giữa host **VN Direct (`api.kingofapi.store/v1`)** và **Default (`kingofapi.store/v1`)**.", steps, usage_totals

            if resp_status >= 400:
                err_detail = (
                    resp_json.get("error", {}).get("message")
                    if isinstance(resp_json, dict) and isinstance(resp_json.get("error"), dict)
                    else str(resp_json)[:400]
                )
                packet_store.add_packet(
                    trace_id=trace_id,
                    direction="Host Core ↔ KingOfAPI LLM",
                    layer="T1_TO_LLM",
                    protocol=f"HTTPS {resp_status} JSON",
                    endpoint=endpoint_url,
                    status="ERROR",
                    http_status=resp_status,
                    duration_ms=elapsed_ms,
                    headers=safe_req_headers,
                    payload={"request_headers": safe_req_headers, "request_body": req_body, "response_headers": resp_headers, "response_body": resp_json},
                    summary=f"KingOfAPI trả HTTP {resp_status}: {str(err_detail)[:120]}",
                )
                await _safe_emit(emit, "wire_log", {
                    "stage": f"LLM Vòng {round_idx} (HTTP {resp_status})",
                    "direction": f"Host Core ↔ {endpoint_url}",
                    "protocol": f"HTTPS {resp_status}",
                    "endpoint": endpoint_url,
                    "status": "ERROR",
                    "http_status": resp_status,
                    "duration_ms": elapsed_ms,
                    "summary": f"HTTP {resp_status} từ KingOfAPI: {str(err_detail)[:120]}",
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "processing": [
                        f"Gửi model `{model_name}` với {len(messages)} messages và {len(req_body['tools'])} MCP tools.",
                        f"Gateway trả lỗi HTTP {resp_status}: {err_detail}",
                    ],
                    "response_headers": resp_headers,
                    "response_body": resp_json,
                })
                return f"❌ **KingOfAPI trả lỗi HTTP {resp_status}:** `{err_detail}`\n\nKiểm tra lại API Key, tên model (`{model_name}`), hoặc xem chi tiết Header/Body ở khung Logs bên trái.", steps, usage_totals

            usage_obj = resp_json.get("usage") if isinstance(resp_json.get("usage"), dict) else {}
            raw_p = int(usage_obj.get("prompt_tokens") or usage_obj.get("input_tokens") or 0)
            c_tok = int(usage_obj.get("completion_tokens") or usage_obj.get("output_tokens") or 0)
            prompt_details = usage_obj.get("prompt_tokens_details") or {}
            cache_read = int(
                prompt_details.get("cached_tokens")
                or usage_obj.get("cached_tokens")
                or usage_obj.get("cache_read_tokens")
                or usage_obj.get("cache_read_input_tokens")
                or 0
            )
            cache_create = int(
                usage_obj.get("cache_write_tokens")
                or usage_obj.get("cache_creation_input_tokens")
                or 0
            )
            # Anthropic/KingOfAPI report `prompt_tokens`/`input_tokens` excluding cache_write (and sometimes cache_read)
            p_tok = (raw_p + cache_read + cache_create) if (raw_p < cache_read or "prompt_tokens" not in usage_obj) else (raw_p + cache_create)
            if p_tok == 0 and c_tok == 0:
                in_chars = len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(req_body['tools'], ensure_ascii=False))
                out_chars = len(json.dumps(resp_json.get("choices") or [], ensure_ascii=False))
                p_tok = max(1, int(round(in_chars / 3.6)))
                c_tok = max(1, int(round(out_chars / 3.6)))
                usage_obj = {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok, "estimated": True}
                resp_json["usage"] = usage_obj
            else:
                usage_obj["prompt_tokens"] = p_tok
                usage_obj["completion_tokens"] = c_tok
                if cache_read:
                    usage_obj["cached_tokens"] = cache_read
                if cache_create:
                    usage_obj["cache_write_tokens"] = cache_create
                resp_json["usage"] = usage_obj
            if usage_obj.get('estimated'):
                usage_totals['estimated'] = True
            usage_totals["prompt_tokens"] += p_tok
            usage_totals["completion_tokens"] += c_tok
            usage_totals["cached_tokens"] += cache_read
            usage_totals["cache_write_tokens"] += cache_create
            creation = usage_obj.get('cache_creation') or {}
            extended = int(creation.get('ephemeral_1h_input_tokens') or 0) if isinstance(creation, dict) else 0
            add_price(usage_totals, model_name, p_tok, c_tok, cache_read, cache_create, extended)

            choices = resp_json.get("choices") or []
            if not choices:
                return f"❌ Phản hồi KingOfAPI không có `choices`: `{json.dumps(resp_json, ensure_ascii=False)[:300]}`", steps, usage_totals

            choice0 = choices[0]
            msg = choice0.get("message") or {}
            # A non-streaming gateway can attach private fields to the assistant message.
            for key in ('reasoning', 'reasoning_content', 'reasoning_details', 'thinking'):
                msg.pop(key, None)
            finish_reason = choice0.get("finish_reason") or ""
            tool_calls = msg.get("tool_calls") or []
            content_text = (msg.get("content") or "").strip()

            proc_notes = [
                f"Model `{resp_json.get('model', model_name)}` phản hồi sau {elapsed_ms}ms"
                + (f" (TTFT: {ttft_ms}ms · stream=true)" if ttft_ms is not None else "")
                + f" (`finish_reason={finish_reason}`).",
                f"Tokens: prompt={usage_obj.get('prompt_tokens', 0)}, completion={usage_obj.get('completion_tokens', 0)}, cached={usage_totals['cached_tokens']}.",
            ]
            if tool_calls:
                tc_names = [tc.get("function", {}).get("name", "?") for tc in tool_calls]
                proc_notes.append(f"LLM yêu cầu gọi {len(tool_calls)} công cụ: {', '.join(tc_names)}.")
            else:
                proc_notes.append("LLM hoàn tất tổng hợp câu trả lời cuối cùng.")

            packet_store.add_packet(
                trace_id=trace_id,
                direction="Host Core ↔ KingOfAPI LLM",
                layer="T1_TO_LLM",
                protocol=f"HTTPS {resp_status} SSE",
                endpoint=endpoint_url,
                status="OK",
                http_status=resp_status,
                duration_ms=elapsed_ms,
                headers=safe_req_headers,
                payload={
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "response_headers": resp_headers,
                    "response_body": resp_json,
                },
                summary=(
                    f"Vòng {round_idx} KingOfAPI ({model_name}): gọi {len(tool_calls)} tool ({elapsed_ms}ms)"
                    if tool_calls
                    else f"Vòng {round_idx} KingOfAPI ({model_name}): chốt câu trả lời ({elapsed_ms}ms)"
                ),
            )

            await _safe_emit(emit, "wire_log", {
                "stage": f"LLM Vòng {round_idx} ({'Tool Calls' if tool_calls else 'Final Answer'})",
                "direction": f"Host Core ↔ {endpoint_url}",
                "protocol": f"HTTPS {resp_status} SSE",
                "endpoint": endpoint_url,
                "status": "OK",
                "http_status": resp_status,
                "duration_ms": elapsed_ms,
                "summary": (
                    f"Vòng {round_idx} · `{model_name}` gọi {', '.join(tc.get('function', {}).get('name', '?') for tc in tool_calls)} ({elapsed_ms}ms)"
                    if tool_calls
                    else f"Vòng {round_idx} · `{model_name}` hoàn tất trả lời ({elapsed_ms}ms)"
                ),
                "request_headers": safe_req_headers,
                "request_body": req_body,
                "processing": proc_notes,
                "response_headers": resp_headers,
                "response_body": resp_json,
            })


            decision = await invoke.finish([(t['function'].get('name'), t['function'].get('arguments')) for t in tool_calls], steps, usage_totals, last=last, truncated=finish_reason == 'length')
            if decision is False:
                continue
            if decision is not None:
                return decision

            assistant_msg: dict[str, Any] = {"role": "assistant", "tool_calls": tool_calls, "content": content_text or None}
            messages.append(assistant_msg)

            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = fn.get("name") or ""
                raw_args = fn.get("arguments") or "{}"
                try:
                    args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception:
                    raise ValueError("Invalid tool arguments")

                step_res = await invoke(fn_name, args_dict, len(steps) + 1)
                steps.append(step_res)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or f"call_{len(steps)}",
                    "content": compact(step_res, history=steps[:-1]),
                })



# ==============================================================================
# LIVE OFFICIAL ANTHROPIC CLAUDE NATIVE API (`/v1/messages` + SSE + 2-BP CACHE)
# Supports Official `https://api.anthropic.com` AND Anthropic-compatible hosts (no `/v1` suffix).
# ==============================================================================
async def _run_live_anthropic_loop(
    *,
    invoke: _ToolCalls,
    compact: Any,
    packet_store: Any,
    trace_id: str,
    scope_note: str,
    system_prompt: str = "",
    tool_specs: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    api_key: str,
    model_name: str,
    base_url: str,
    emit: Any = None,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    """
    Native Anthropic Messages API client (`/v1/messages`) with:
    - Official `x-api-key` + `anthropic-version: 2023-06-01` headers (key strictly in RAM, masked in logs).
    - Optimal 2-Breakpoint Prompt Caching (BP1 on `system[-1]` covering tools+system+scope; BP2 on committed `history_tail`, NEVER on 1-use tool_results!).
    - Native Anthropic SSE streaming + exact official `input_tokens` / `cache_read_input_tokens` / `cache_creation_input_tokens` / `output_tokens`.
    """
    clean_base = (base_url or ANTHROPIC_DEFAULT_BASE_URL).strip().rstrip("/")
    if clean_base.endswith("/v1/messages"):
        endpoint_url = clean_base
    elif clean_base.endswith("/v1"):
        endpoint_url = f"{clean_base}/messages"
    else:
        endpoint_url = f"{clean_base}/v1/messages"

    active_sys_prompt = system_prompt or ''
    session_scope_ctx = (scope_note or "").strip()
    use_prompt_cache = True

    anthropic_tools = [
        {
            "name": t["name"],
            "description": t["description"],
            "input_schema": t["inputSchema"],
        }
        for t in tool_specs
    ]

    def _build_system_blocks(with_cache: bool) -> list[dict[str, Any]]:
        full_sys = f"{active_sys_prompt}\n\n{session_scope_ctx}" if session_scope_ctx else active_sys_prompt
        blk: dict[str, Any] = {"type": "text", "text": full_sys}
        if with_cache:
            blk["cache_control"] = {"type": "ephemeral"}
        return [blk]

    messages = [{'role': h['role'], 'content': h['content']} for h in history]
    history_tail_idx = (len(messages) - 1) if len(messages) >= 2 else -1

    if messages and messages[-1]["role"] == "user":
        messages.append({"role": "assistant", "content": "Dạ, em đã nắm thông tin."})
        history_tail_idx = len(messages) - 1
    messages.append({"role": "user", "content": user_message})

    def _prepare_anthropic_messages(base_msgs: list[dict[str, Any]], with_hist_bp: bool, hist_idx: int) -> list[dict[str, Any]]:
        snap = [dict(m) for m in base_msgs]
        if not with_hist_bp or hist_idx < 0 or hist_idx >= len(snap):
            return snap
        target = snap[hist_idx]
        if isinstance(target.get("content"), str) and target["content"]:
            target["content"] = [{"type": "text", "text": target["content"], "cache_control": {"type": "ephemeral"}}]
        return snap

    steps: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cache_write_tokens": 0}
    masked_key = _mask_secret(api_key)

    real_headers = {
        "content-type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    safe_req_headers = {
        "content-type": "application/json",
        "x-api-key": f"{masked_key} (chỉ giữ trong RAM phiên này)",
        "anthropic-version": "2023-06-01",
    }

    timeout_cfg = httpx.Timeout(connect=12.0, read=75.0, write=15.0, pool=10.0)

    async with httpx.AsyncClient(timeout=timeout_cfg) as http_client:
        for round_idx in range(1, 9):
            last = finish_only(round_idx, usage_totals)
            req_body: dict[str, Any] = {
                "model": model_name,
                "max_tokens": 2048,
                "system": _build_system_blocks(use_prompt_cache),
                "messages": _prepare_anthropic_messages(messages, use_prompt_cache, history_tail_idx),
                "stream": True,
            }
            req_body['tools'] = final_spec(anthropic_tools, steps) if last else anthropic_tools
            req_body['tool_choice'] = {'type': 'any'}



            t0 = time.perf_counter()
            ttft_ms: float | None = None
            resp_status = 0
            resp_headers: dict[str, str] = {}
            resp_json: dict[str, Any] = {}

            async def _do_anthropic_stream(payload_body: dict[str, Any]) -> tuple[int, dict[str, str], dict[str, Any], float, float | None]:
                local_t0 = time.perf_counter()
                local_ttft: float | None = None
                usage_totals['model_calls'] = usage_totals.get('model_calls', 0) + 1
                async with http_client.stream("POST", endpoint_url, headers=real_headers, json=payload_body) as resp:
                    st_code = resp.status_code
                    r_hdrs = {k: v for k, v in resp.headers.items()}
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if st_code >= 400 or "text/event-stream" not in ctype:
                        raw_b = await resp.aread()
                        raw_t = raw_b.decode("utf-8", errors="replace")
                        dt = round((time.perf_counter() - local_t0) * 1000.0, 2)
                        try:
                            rj = json.loads(raw_t)
                        except Exception:
                            rj = {"raw_text": raw_t[:2000]}
                        return st_code, r_hdrs, rj, dt, local_ttft

                    blocks_by_idx: dict[int, dict[str, Any]] = {}
                    json_parts_by_idx: dict[int, list[str]] = {}
                    usage_acc: dict[str, Any] = {
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                    }
                    stop_reason = ""
                    model_acc = model_name
                    saw_tool_use = False
                    announced = set()

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            continue
                        try:
                            ev = json.loads(data_str)
                        except Exception:
                            continue
                        ev_type = ev.get("type") or ""
                        if ev_type == "message_start":
                            m_obj = ev.get("message") or {}
                            if m_obj.get("model"):
                                model_acc = m_obj["model"]
                            u0 = m_obj.get("usage") or {}
                            if u0.get('cache_creation'):
                                usage_acc['cache_creation'] = u0['cache_creation']
                            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                                if u0.get(k) is not None:
                                    usage_acc[k] = int(u0[k])
                        elif ev_type == "content_block_start":
                            b_idx = int(ev.get("index", 0))
                            cb = dict(ev.get("content_block") or {})
                            b_type = cb.get("type") or ""
                            if b_type == "tool_use":
                                saw_tool_use = True
                                if local_ttft is None:
                                    local_ttft = round((time.perf_counter() - local_t0) * 1000.0, 1)
                                name, initial = cb.get('name') or '', cb.get('input') or {}
                                blocks_by_idx[b_idx] = {"type": "tool_use", "id": cb.get("id") or f"toolu_{round_idx}_{b_idx}", "name": name, "input": initial}
                                json_parts_by_idx[b_idx] = []
                                if initial and await invoke.preview(name, json.dumps(initial)):
                                    announced.add(b_idx)
                            elif b_type == "text":
                                blocks_by_idx[b_idx] = {"type": "text", "text": cb.get("text") or ""}
                        elif ev_type == "content_block_delta":
                            b_idx = int(ev.get("index", 0))
                            delta = ev.get("delta") or {}
                            d_type = delta.get("type") or ""
                            if d_type == "text_delta":
                                txt_d = delta.get("text") or ""
                                if txt_d:
                                    if local_ttft is None:
                                        local_ttft = round((time.perf_counter() - local_t0) * 1000.0, 1)
                                    blocks_by_idx.setdefault(b_idx, {"type": "text", "text": ""})
                                    blocks_by_idx[b_idx]["text"] += txt_d

                            elif d_type == "input_json_delta":
                                pj = delta.get("partial_json") or ""
                                if pj:
                                    parts = json_parts_by_idx.setdefault(b_idx, [])
                                    parts.append(pj)
                                    name = blocks_by_idx.get(b_idx, {}).get('name')
                                    if b_idx not in announced and name and await invoke.preview(name, ''.join(parts)):
                                        announced.add(b_idx)
                        elif ev_type == "content_block_stop":
                            b_idx = int(ev.get("index", 0))
                            blk = blocks_by_idx.get(b_idx)
                            if blk and blk.get("type") == "tool_use":
                                raw_j = "".join(json_parts_by_idx.get(b_idx) or []).strip()
                                if raw_j:
                                    try:
                                        blk["input"] = json.loads(raw_j)
                                    except Exception:
                                        blk["input"] = {}
                        elif ev_type == "message_delta":
                            d_obj = ev.get("delta") or {}
                            if d_obj.get("stop_reason"):
                                stop_reason = d_obj["stop_reason"]
                            u_d = ev.get("usage") or {}
                            if u_d.get('cache_creation'):
                                usage_acc['cache_creation'] = u_d['cache_creation']
                            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                                if u_d.get(k) is not None:
                                    usage_acc[k] = int(u_d[k])

                    dt = round((time.perf_counter() - local_t0) * 1000.0, 2)
                    content_blocks = [blocks_by_idx[i] for i in sorted(blocks_by_idx)]
                    rj = {
                        "model": model_acc,
                        "streamed": True,
                        "ttft_ms": local_ttft,
                        "stop_reason": stop_reason or ("tool_use" if saw_tool_use else "end_turn"),
                        "content": content_blocks,
                        "usage": usage_acc,
                    }
                    return st_code, r_hdrs, rj, dt, local_ttft

            try:
                resp_status, resp_headers, resp_json, elapsed_ms, ttft_ms = await _do_anthropic_stream(req_body)
            except Exception as exc:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                err_msg = f"Lỗi kết nối tới Anthropic `{endpoint_url}`: {exc}"
                packet_store.add_packet(
                    trace_id=trace_id,
                    direction="Host Core → Anthropic Claude",
                    layer="T1_TO_LLM",
                    protocol="HTTPS POST SSE",
                    endpoint=endpoint_url,
                    status="ERROR",
                    http_status=0,
                    duration_ms=elapsed_ms,
                    headers=safe_req_headers,
                    payload={"request_body": req_body, "error": str(exc)},
                    summary=err_msg,
                )
                await _safe_emit(emit, "wire_log", {
                    "stage": f"Anthropic Vòng {round_idx} (Network Error)",
                    "direction": f"Host Core → {endpoint_url}",
                    "protocol": "HTTPS POST SSE",
                    "endpoint": endpoint_url,
                    "status": "ERROR",
                    "http_status": 0,
                    "duration_ms": elapsed_ms,
                    "summary": err_msg,
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "processing": [f"Gửi Anthropic Messages API (`{model_name}`) thất bại sau {elapsed_ms}ms."],
                    "response_headers": {},
                    "response_body": {"error": str(exc)},
                })
                return f"❌ {err_msg}", steps, usage_totals

            if resp_status >= 400 and use_prompt_cache and resp_status in (400, 422):
                err_txt_chk = json.dumps(resp_json, ensure_ascii=False).lower()
                if "cache_control" in err_txt_chk or "ephemeral" in err_txt_chk:
                    use_prompt_cache = False
                    req_body["system"] = _build_system_blocks(False)
                    req_body["messages"] = _prepare_anthropic_messages(messages, False, history_tail_idx)
                    resp_status, resp_headers, resp_json, elapsed_ms, ttft_ms = await _do_anthropic_stream(req_body)

            if resp_status >= 400:
                err_detail = (
                    resp_json.get("error", {}).get("message")
                    if isinstance(resp_json, dict) and isinstance(resp_json.get("error"), dict)
                    else str(resp_json)[:400]
                )
                packet_store.add_packet(
                    trace_id=trace_id,
                    direction="Host Core ↔ Anthropic Claude",
                    layer="T1_TO_LLM",
                    protocol=f"HTTPS {resp_status} JSON",
                    endpoint=endpoint_url,
                    status="ERROR",
                    http_status=resp_status,
                    duration_ms=elapsed_ms,
                    headers=safe_req_headers,
                    payload={"request_headers": safe_req_headers, "request_body": req_body, "response_headers": resp_headers, "response_body": resp_json},
                    summary=f"Anthropic trả HTTP {resp_status}: {str(err_detail)[:120]}",
                )
                await _safe_emit(emit, "wire_log", {
                    "stage": f"Anthropic Vòng {round_idx} (HTTP {resp_status})",
                    "direction": f"Host Core ↔ {endpoint_url}",
                    "protocol": f"HTTPS {resp_status}",
                    "endpoint": endpoint_url,
                    "status": "ERROR",
                    "http_status": resp_status,
                    "duration_ms": elapsed_ms,
                    "summary": f"HTTP {resp_status} từ Anthropic: {str(err_detail)[:120]}",
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "processing": [f"Gửi Anthropic Messages API (`{model_name}`) nhận lỗi HTTP {resp_status}: {err_detail}"],
                    "response_headers": resp_headers,
                    "response_body": resp_json,
                })
                return f"❌ **Anthropic API trả lỗi HTTP {resp_status}:** `{err_detail}`\n\nKiểm tra lại `x-api-key` (bắt đầu bằng `sk-ant-...`) và tên model chính thức (VD: `claude-haiku-4-5-20251001`, `claude-sonnet-4-5-20250929`).", steps, usage_totals

            usage_obj = resp_json.get("usage") if isinstance(resp_json.get("usage"), dict) else {}
            raw_in = int(usage_obj.get("input_tokens") or 0)
            cache_read = int(usage_obj.get("cache_read_input_tokens") or 0)
            cache_create = int(usage_obj.get("cache_creation_input_tokens") or 0)
            c_tok = int(usage_obj.get("output_tokens") or 0)
            p_tok = raw_in + cache_read + cache_create
            usage_obj["prompt_tokens"] = p_tok
            usage_obj["completion_tokens"] = c_tok
            usage_obj["cached_tokens"] = cache_read
            usage_obj["cache_write_tokens"] = cache_create
            resp_json["usage"] = usage_obj

            usage_totals["prompt_tokens"] += p_tok
            usage_totals["completion_tokens"] += c_tok
            usage_totals["cached_tokens"] += cache_read
            usage_totals["cache_write_tokens"] += cache_create
            creation = usage_obj.get('cache_creation') or {}
            extended = int(creation.get('ephemeral_1h_input_tokens') or 0) if isinstance(creation, dict) else 0
            add_price(usage_totals, model_name, p_tok, c_tok, cache_read, cache_create, extended)

            content_blocks = [b for b in resp_json.get("content") or [] if b.get('type') in ('text', 'tool_use')]
            resp_json['content'] = content_blocks
            stop_reason = resp_json.get("stop_reason") or ""
            tool_uses = [b for b in content_blocks if b.get('type') == 'tool_use']

            proc_notes = [
                f"Anthropic Native `{resp_json.get('model', model_name)}` phản hồi sau {elapsed_ms}ms"
                + (f" (TTFT: {ttft_ms}ms · stream=true)" if ttft_ms is not None else "")
                + f" (`stop_reason={stop_reason}`).",
                f"Tokens: in={p_tok} (uncached={raw_in}, read={cache_read}, write={cache_create}), out={c_tok}.",
            ]
            if tool_uses:
                proc_notes.append(f"Claude gọi {len(tool_uses)} công cụ: {', '.join(tu.get('name', '?') for tu in tool_uses)}.")
            else:
                proc_notes.append("Claude hoàn tất tổng hợp câu trả lời cuối cùng.")

            packet_store.add_packet(
                trace_id=trace_id,
                direction="Host Core ↔ Anthropic Claude",
                layer="T1_TO_LLM",
                protocol=f"HTTPS {resp_status} SSE",
                endpoint=endpoint_url,
                status="OK",
                http_status=resp_status,
                duration_ms=elapsed_ms,
                headers=safe_req_headers,
                payload={
                    "request_headers": safe_req_headers,
                    "request_body": req_body,
                    "response_headers": resp_headers,
                    "response_body": resp_json,
                },
                summary=(
                    f"Vòng {round_idx} Anthropic ({model_name}): gọi {len(tool_uses)} tool ({elapsed_ms}ms)"
                    if tool_uses
                    else f"Vòng {round_idx} Anthropic ({model_name}): chốt câu trả lời ({elapsed_ms}ms)"
                ),
            )

            await _safe_emit(emit, "wire_log", {
                "stage": f"Anthropic Vòng {round_idx} ({'Tool Use' if tool_uses else 'Final Answer'})",
                "direction": f"Host Core ↔ {endpoint_url}",
                "protocol": f"HTTPS {resp_status} SSE",
                "endpoint": endpoint_url,
                "status": "OK",
                "http_status": resp_status,
                "duration_ms": elapsed_ms,
                "summary": (
                    f"Vòng {round_idx} · `{model_name}` gọi {', '.join(tu.get('name', '?') for tu in tool_uses)} ({elapsed_ms}ms)"
                    if tool_uses
                    else f"Vòng {round_idx} · `{model_name}` hoàn tất trả lời ({elapsed_ms}ms)"
                ),
                "request_headers": safe_req_headers,
                "request_body": req_body,
                "processing": proc_notes,
                "response_headers": resp_headers,
                "response_body": resp_json,
            })


            decision = await invoke.finish([(t.get('name'), t.get('input')) for t in tool_uses], steps, usage_totals, last=last, truncated=resp_json.get('stop_reason') == 'max_tokens')
            if decision is False:
                continue
            if decision is not None:
                return decision

            asst_blocks: list[dict[str, Any]] = []
            for b in content_blocks:
                if b.get("type") == "text" and (b.get("text") or "").strip():
                    asst_blocks.append({"type": "text", "text": b["text"]})
                elif b.get("type") == "tool_use":
                    asst_blocks.append({
                        "type": "tool_use",
                        "id": b.get("id") or f"toolu_{round_idx}",
                        "name": b.get("name") or "",
                        "input": b.get("input") if isinstance(b.get("input"), dict) else {},
                    })
            messages.append({"role": "assistant", "content": asst_blocks})

            tool_result_blocks: list[dict[str, Any]] = []
            for tu in tool_uses:
                fn_name = tu.get("name") or ""
                tu_id = tu.get("id") or f"toolu_{len(steps) + 1}"
                args_dict = tu.get('input')
                if not isinstance(args_dict, dict):
                    raise ValueError('Invalid tool arguments')

                step_res = await invoke(fn_name, args_dict, len(steps) + 1)
                steps.append(step_res)
                tool_result_blocks.append({
                    "type": "tool_result",
                    "tool_use_id": tu_id,
                    "content": compact(step_res, history=steps[:-1]),
                })

            messages.append({"role": "user", "content": tool_result_blocks})



# ==============================================================================
# LIVE ANTIGRAVITY CLI (`agy.exe`) CLOUD-LLM EMULATOR (100% STATELESS API PARITY)
# ==============================================================================
_AGY_CLI_DEFAULT_PATH = Path.home() / ".gemini" / "bin" / "agy.exe"
_AGY_TURN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "finish_reason": {
            "type": "string",
            "enum": ["tool_calls", "stop"],
        },
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                    },
                    "arguments_json": {
                        "type": "string",
                    },
                },
                "required": ["name", "arguments_json"],
            },
        },
        "content": {
            "type": "string",
        },

    },
    "required": ["finish_reason", "tool_calls", "content"],
}


def _resolve_agy_binary() -> str:
    if _AGY_CLI_DEFAULT_PATH.exists():
        return str(_AGY_CLI_DEFAULT_PATH)
    found = shutil.which("agy") or shutil.which("agy.exe")
    if found:
        return found
    raise RuntimeError(f"Không tìm thấy `agy.exe` tại `{_AGY_CLI_DEFAULT_PATH}` hoặc trong PATH.")


async def _invoke_agy_cli_chat_completion(
    *,
    tool_specs: list[dict[str, Any]],
    model_name: str,
    messages: list[dict[str, Any]],
    trace_id: str,
    turn_idx: int,
) -> tuple[dict[str, Any], dict[str, int], float]:
    """
    Invokes `agy.exe --print` inside an empty isolated temp sandbox directory with `--json-schema`,
    emulating a pure stateless Cloud LLM `POST /v1/chat/completions` call with scoped MCP function declarations.
    Zero workspace files, zero JWT, zero DB credentials are accessible to `agy.exe`.
    """
    agy_bin = _resolve_agy_binary()
    sandbox_dir = Path(tempfile.gettempdir()) / "saokhue_agy_cloud_llm_sandbox"
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    schema_path = sandbox_dir / "chat_completion_turn_schema.json"
    schema_path.write_text(json.dumps(_AGY_TURN_JSON_SCHEMA, ensure_ascii=False), encoding='utf-8')

    envelope = (
        "CRITICAL RUNTIME CONTRACT (CLOUD LLM API EMULATION MODE):\n"
        "- You are acting strictly as a remote, stateless Cloud LLM Chat Completions endpoint.\n"
        "- DO NOT invoke any CLI/filesystem/shell built-in tools whatsoever; you are in an empty sandbox.\n"
        "- Read the `TOOLS_SCHEMA` and `MESSAGES` array below and respond IMMEDIATELY matching `--json-schema`:\n"
        "  * If you need data from one or more MCP tools, "
        "set `finish_reason` = `\"tool_calls\"`, populate `tool_calls` with `{name, arguments_json}` (where `arguments_json` is a valid JSON object string matching the tool's `inputSchema`), and set `content` = `\"\"`.\n"
        "  * If a previous `role: \"tool\"` returned an error (`isError: true`), self-correct your SQL/arguments and emit a new `tool_calls` turn!\n"
        "  * Always end by calling finish alone with answer and tables via tool_calls. Never use plain content.\n\n"
        f"=== TOOLS_SCHEMA (MCP Tools) ===\n{json.dumps(tool_specs, ensure_ascii=False)}\n\n"
        f"=== MESSAGES ===\n{json.dumps(messages, ensure_ascii=False)}"
    )

    stdin_ndjson = (json.dumps({"event": "user", "message": {"content": envelope}}, ensure_ascii=False) + "\n").encode("utf-8")

    cmd_args = [
        agy_bin,
        "--model",
        model_name,
        "--disable-slash-commands",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--json-schema",
        str(schema_path),
    ]

    t0 = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *cmd_args,
        cwd=str(sandbox_dir),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(input=stdin_ndjson), timeout=110.0)

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    stdout_s = stdout_b.decode("utf-8", errors="replace").strip()
    stderr_s = stderr_b.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0 or not stdout_s:
        raise RuntimeError(f"agy.exe lỗi (rc={proc.returncode}): {stderr_s[:400] or stdout_s[:400]}")

    result_obj: dict[str, Any] = {}
    for ln in reversed(stdout_s.splitlines()):
        ln_s = ln.strip()
        if not (ln_s.startswith("{") and ln_s.endswith("}")):
            continue
        try:
            parsed = json.loads(ln_s)
        except Exception:
            continue
        if parsed.get("event") == "result" and isinstance(parsed.get("result"), dict):
            result_obj = parsed["result"]
            break
        if "structured_output" in parsed or "response" in parsed:
            result_obj = parsed
            break

    if not result_obj:
        raise RuntimeError(f"agy.exe không trả event result hợp lệ: {stdout_s[-400:]}")

    structured = result_obj.get("structured_output")
    if not isinstance(structured, dict):
        resp_txt = (result_obj.get("response") or "").strip()
        if resp_txt.startswith("```"):
            resp_txt = "\n".join(l for l in resp_txt.splitlines() if not l.strip().startswith("```")).strip()
        structured = json.loads(resp_txt)

    u = result_obj.get("usage") or {}
    turn_usage = {
        "prompt_tokens": int(u.get("input_tokens") or 0),
        "completion_tokens": int(u.get("output_tokens") or 0),
        "cached_tokens": int(u.get("cache_read_tokens") or 0),
    }
    return structured, turn_usage, dt_ms


async def _run_live_agy_cli_loop(
    *,
    invoke: _ToolCalls,
    compact: Any,
    packet_store: Any,
    trace_id: str,
    tool_specs: list[dict[str, Any]],
    history: list[dict[str, Any]],
    user_message: str,
    model_name: str,
    emit: Any = None,
    scope_note: str = "",
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": scope_note}]
    recent_hist = history
    for h in recent_hist:
        txt = str(h["content"] or "")
        messages.append({"role": h["role"], "content": txt})
    cur_u = user_message
    messages.append({"role": "user", "content": cur_u})

    steps: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}

    for turn_idx in range(1, 9):
        last = finish_only(turn_idx, usage_totals)
        usage_totals['model_calls'] = usage_totals.get('model_calls', 0) + 1
        packet_store.add_packet(
            trace_id=trace_id,
            direction=f"MCP Host → Cloud LLM via AGY CLI (Vòng {turn_idx})",
            layer="T1_TO_LLM",
            protocol=f"agy.exe --print ({model_name})",
            endpoint="agy://chat.completions",
            status="SENT",
            duration_ms=0.5,
            payload={
                "model": model_name,
                "zero_jwt_in_prompt": True,
                "tools_count": len(tool_specs),
                "messages_count": len(messages),
                "last_message_preview": str(messages[-1].get("content", ""))[:320],
            },
            summary=f"Gửi Prefix cố định + Suffix động ({len(messages)} msg, 0% JWT) lên LLM `{model_name}` qua `agy.exe`",
        )

        structured, turn_u, llm_ms = await _invoke_agy_cli_chat_completion(
            tool_specs=final_spec(tool_specs, steps) if last else tool_specs,
            model_name=model_name,
            messages=messages,
            trace_id=trace_id,
            turn_idx=turn_idx,
        )
        usage_totals["prompt_tokens"] += turn_u["prompt_tokens"]
        usage_totals["completion_tokens"] += turn_u["completion_tokens"]
        usage_totals["cached_tokens"] += turn_u["cached_tokens"]

        finish_reason = structured.get("finish_reason", "stop")
        tcalls = structured.get("tool_calls") or []
        content_text = (structured.get("content") or "").strip()

        packet_store.add_packet(
            trace_id=trace_id,
            direction=f"Cloud LLM (AGY CLI) → MCP Host (Vòng {turn_idx}: `{finish_reason}`)",
            layer="LLM_TO_T1",
            protocol="JSON Schema Structured Output",
            endpoint="agy://chat.completions",
            status="OK",
            duration_ms=llm_ms,
            payload={
                "finish_reason": finish_reason,
                "tool_calls": tcalls,
                "content_preview": content_text[:300],
                "usage": turn_u,
            },
            summary=(
                f"LLM trả `finish_reason='{finish_reason}'` ({len(tcalls)} tool_calls) sau {llm_ms}ms"
                if finish_reason == "tool_calls" and tcalls
                else f"LLM chốt câu trả lời cuối (`finish_reason='stop'`) sau {llm_ms}ms"
            ),
        )

        decision = await invoke.finish([(t.get('name'), t.get('arguments_json')) for t in tcalls], steps, usage_totals, last=last)
        if decision is False:
            continue
        if decision is not None:
            return decision

        assistant_tc_record = []
        tool_msgs_to_append = []
        for idx_tc, tc in enumerate(tcalls, 1):
            tc_id = f"call_agy_{turn_idx}_{idx_tc}"
            t_name = str(tc.get("name") or "").strip()
            raw_args_str = tc.get("arguments_json") or "{}"
            try:
                args_dict = json.loads(raw_args_str) if isinstance(raw_args_str, str) else dict(raw_args_str)
                if not isinstance(args_dict, dict):
                    args_dict = {}
            except Exception as parse_exc:
                args_dict = {"_malformed_json_error": str(parse_exc)}

            assistant_tc_record.append({"id": tc_id, "name": t_name, "arguments": args_dict})

            if "_malformed_json_error" in args_dict:
                tool_msgs_to_append.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "name": t_name,
                    "content": json.dumps({"isError": True, "error": f"arguments_json không hợp lệ: {args_dict['_malformed_json_error']}"}, ensure_ascii=False),
                })
                continue

            step_res = await invoke(t_name, args_dict, len(steps) + 1)
            steps.append(step_res)
            tool_msgs_to_append.append({
                "role": "tool",
                "tool_call_id": tc_id,
                "name": t_name,
                "content": compact(step_res, history=steps[:-1]),
            })

        messages.append({
            "role": "assistant",
            "tool_calls": assistant_tc_record,
        })
        messages.extend(tool_msgs_to_append)

async def run_model(*, provider, invoke, compact, packet_store, trace_id, system_prompt,
                    scope_note, tool_specs, history, message, api_key, model_name, base_url, emit=None):
    system_prompt = (system_prompt + '\n' + progress.GUIDANCE).strip()
    calls = _ToolCalls(invoke, emit, api_key, tool_specs)
    params = dict(invoke=calls, compact=compact, packet_store=packet_store, trace_id=trace_id,
                  scope_note=scope_note, tool_specs=progress.with_updates(tool_specs), history=history,
                  user_message=message, model_name=model_name, emit=calls.wire)
    clients = {'kingofapi': _run_live_kingofapi_loop, 'anthropic': _run_live_anthropic_loop,
               'openai': _run_live_openai_loop, 'gemini': _run_live_gemini_loop,
               'agy_cli': _run_live_agy_cli_loop}
    if provider in ('anthropic', 'kingofapi'):
        params['system_prompt'] = system_prompt
    else:
        params['scope_note'] = (system_prompt + '\n' + scope_note).strip()
    if provider != 'agy_cli':
        params['api_key'] = api_key
    if provider in ('anthropic', 'kingofapi', 'openai'):
        params['base_url'] = base_url or (DEFAULT_OPENAI_BASE_URL if provider == 'openai' else '')
    answer, steps, usage = await clients[provider](**params)
    finish_price(usage)
    return answer, steps, usage
