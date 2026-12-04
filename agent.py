# agent.py
# The agent loop: send the task to Claude, execute the tool calls it requests
# (only if they are in the session's allowlist), feed results back, and stop
# on a final answer or when a budget runs out.

import os
from typing import Callable

import anthropic

from config import DEFAULT_LIMITS, SessionLimits, ToolsetConfig
from session import Session
from tools import TOOL_REGISTRY

# Model powering the agent. Override with the AGENT_MODEL environment variable.
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TOKENS = 16_000

# Approver: given (tool_name, tool_inputs), return True to allow the call.
Approver = Callable[[str, dict], bool]

# Tools that run code and therefore go through the approver when one is set.
APPROVAL_REQUIRED = {"run_python"}


def get_model() -> str:
    return os.environ.get("AGENT_MODEL") or DEFAULT_MODEL


def run_agent(
    task: str,
    config: ToolsetConfig,
    session: Session,
    limits: SessionLimits = DEFAULT_LIMITS,
    approver: Approver | None = None,
    client=None,
) -> str:
    """
    Run an agent to completion on a task and return its final text answer.

    task     - the instruction for the agent
    config   - which tools are available
    session  - an active Session (sandbox_dir and logger)
    limits   - iteration, tool call, and output budgets
    approver - if set, called before every tool in APPROVAL_REQUIRED
    client   - an Anthropic client (injected in tests); created if None
    """
    client = client or anthropic.Anthropic()
    model = get_model()
    allowed = set(config.allowed_tools)

    # The model only ever sees schemas for allowed tools.
    allowed_schemas = [
        TOOL_REGISTRY[name]["schema"]
        for name in config.allowed_tools
        if name in TOOL_REGISTRY
    ]

    messages: list[dict] = [{"role": "user", "content": task}]
    usage = {"input_tokens": 0, "output_tokens": 0}
    tool_calls = 0
    final_answer = ""
    stop_note = ""

    print(f"[agent] model: {model}")
    print(f"[agent] task: {task}")
    print(f"[agent] tools available: {[s['name'] for s in allowed_schemas]}")
    print()

    for iteration in range(1, limits.max_iterations + 1):
        print(f"[agent] --- iteration {iteration} ---")

        response = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            tools=allowed_schemas,
            messages=messages,
        )
        _add_usage(usage, response)
        session.logger.log_usage(iteration, _usage_dict(response))

        # Keep the full content (including any thinking blocks) in history.
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            final_answer = _extract_text(response.content)
            session.logger.log_final_answer(final_answer)
            print(f"[agent] done. final answer:\n{final_answer}")
            break

        if response.stop_reason != "tool_use":
            stop_note = f"Stopped: unexpected stop reason '{response.stop_reason}'."
            session.logger.log_error(stop_note)
            print(f"[agent] ERROR: {stop_note}")
            final_answer = stop_note
            break

        tool_results = []
        budget_hit = False
        for block in response.content:
            if block.type != "tool_use":
                continue

            if tool_calls >= limits.max_tool_calls:
                result, is_error, budget_hit = (
                    f"ERROR: tool call budget ({limits.max_tool_calls}) exhausted.", True, True
                )
            else:
                tool_calls += 1
                print(f"[agent] tool call: {block.name}({_preview(block.input)})")
                session.logger.log_tool_call(block.name, block.input)
                result, is_error = _execute(block.name, block.input, allowed, session, approver)

            result = _truncate(result, limits.max_output_chars)
            print(f"[agent] tool result: {result[:120]}{'...' if len(result) > 120 else ''}")
            session.logger.log_tool_result(block.name, result)

            entry = {"type": "tool_result", "tool_use_id": block.id, "content": result}
            if is_error:
                entry["is_error"] = True
            tool_results.append(entry)

        # Every tool_use block gets a result in a single user message.
        messages.append({"role": "user", "content": tool_results})

        if budget_hit:
            stop_note = f"Stopped: tool call budget ({limits.max_tool_calls}) exhausted."
            session.logger.log_error(stop_note)
            print(f"[agent] ERROR: {stop_note}")
            final_answer = stop_note
            break

    else:
        stop_note = f"Agent hit iteration limit ({limits.max_iterations}) without completing the task."
        session.logger.log_error(stop_note)
        print(f"[agent] ERROR: {stop_note}")
        final_answer = stop_note

    summary = (
        f"[summary] model={model} iterations={iteration} tool_calls={tool_calls} "
        f"input_tokens={usage['input_tokens']} output_tokens={usage['output_tokens']}"
    )
    session.logger.log_summary({
        "model": model,
        "iterations": iteration,
        "tool_calls": tool_calls,
        **usage,
        "stopped_early": bool(stop_note),
    })
    print(summary)
    return final_answer


def _execute(tool_name, tool_inputs, allowed, session, approver) -> tuple[str, bool]:
    """Allowlist check, optional approval, then dispatch. Returns (result, is_error)."""
    if tool_name not in allowed:
        msg = f"ERROR: tool '{tool_name}' is not allowed in this session."
        session.logger.log_error(msg)
        return msg, True

    if approver is not None and tool_name in APPROVAL_REQUIRED:
        approved = approver(tool_name, tool_inputs)
        session.logger.log_approval(tool_name, approved)
        if not approved:
            return f"DENIED: the user did not approve this {tool_name} call.", True

    result = _dispatch_tool(tool_name, tool_inputs, session.sandbox_dir)
    return result, result.startswith("ERROR")


def _dispatch_tool(tool_name: str, tool_inputs: dict, sandbox_dir: str) -> str:
    """Call a registered tool. Never raises."""
    if tool_name not in TOOL_REGISTRY:
        return f"ERROR: Unknown tool '{tool_name}'."
    if not isinstance(tool_inputs, dict):
        return "ERROR: tool input must be an object."

    tool_fn = TOOL_REGISTRY[tool_name]["fn"]
    try:
        return tool_fn(**tool_inputs, sandbox_dir=sandbox_dir)
    except Exception as e:
        return f"ERROR: Tool '{tool_name}' raised {type(e).__name__}: {e}"


def _usage_dict(response) -> dict:
    u = getattr(response, "usage", None)
    return {
        "input_tokens": getattr(u, "input_tokens", 0) or 0,
        "output_tokens": getattr(u, "output_tokens", 0) or 0,
    }


def _add_usage(total: dict, response) -> None:
    for k, v in _usage_dict(response).items():
        total[k] += v


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


def _preview(inputs) -> str:
    s = repr(inputs)
    return s if len(s) <= 200 else s[:200] + "..."


def _extract_text(content_blocks) -> str:
    """Pull plain text out of an assistant response's content blocks."""
    return "\n".join(
        block.text for block in content_blocks if getattr(block, "type", None) == "text"
    ).strip()
