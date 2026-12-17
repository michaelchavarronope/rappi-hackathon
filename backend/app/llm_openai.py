"""Proveedor LLM opcional compatible con la API de OpenAI (Groq, Gemini, OpenRouter...).

Usa las mismas herramientas y validación que agent.py. Se activa si LLM_API_KEY está definida.
Variables: LLM_API_KEY, LLM_BASE_URL (default Groq), LLM_MODEL.
"""
from __future__ import annotations

import json
import logging
import os
import time

import httpx

from .agent import MAX_ITERATIONS, TOTAL_TIMEOUT_S, _clean_messages, _Ctx, build_system_prompt, execute_tool, tool_definitions

log = logging.getLogger("llm_openai")
DEFAULT_BASE = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def enabled() -> bool:
    return bool(os.getenv("LLM_API_KEY", "").strip())


def _tools() -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}} for t in tool_definitions()]


def run_openai_agent(messages: list[dict]) -> dict:
    key = os.environ["LLM_API_KEY"].strip()
    base = (os.getenv("LLM_BASE_URL") or DEFAULT_BASE).rstrip("/")
    model = os.getenv("LLM_MODEL") or DEFAULT_MODEL
    ctx, calls = _Ctx(), []
    convo = [{"role": "system", "content": build_system_prompt(ctx.bounds)}] + _clean_messages(messages)
    deadline = time.monotonic() + TOTAL_TIMEOUT_S
    tools = _tools()
    with httpx.Client(headers={"Authorization": f"Bearer {key}"}) as http:
        for i in range(MAX_ITERATIONS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Tiempo máximo del agente agotado")
            body = {"model": model, "messages": convo, "temperature": 0.1, "max_tokens": 2048}
            if i < MAX_ITERATIONS:
                body |= {"tools": tools, "tool_choice": "auto"}
            for attempt in range(3):  # reintento ante saturación (429/5xx)
                r = http.post(f"{base}/chat/completions", json=body, timeout=max(deadline - time.monotonic(), 5))
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                    break
                time.sleep(1.5 * (attempt + 1))
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            tcs = msg.get("tool_calls") or []
            if not tcs:
                return {"answer": (msg.get("content") or "").strip() or "No obtuve una respuesta.",
                        "tool_calls": calls, "filters": ctx.filters, "engine": f"llm:{model}"}
            convo.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tcs})
            for tc in tcs:
                name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                    calls.append({"name": name, "input": args})
                    content = execute_tool(name, args, ctx)
                except Exception as exc:  # el modelo ve el error y puede corregir argumentos
                    content = f"Error: {exc}"
                convo.append({"role": "tool", "tool_call_id": tc["id"], "content": content})
    raise RuntimeError("El agente no terminó dentro del límite de pasos")
