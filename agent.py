# agent.py
# The agent loop — sends tasks to Claude, handles tool_use responses,
# dispatches tool calls, and feeds results back until the task is complete.

import anthropic

from config import ToolsetConfig
from session import Session
from tools import TOOL_REGISTRY

# The model powering the agent
AGENT_MODEL = "claude-sonnet-4-6"

# Hard limit on loop iterations — prevents runaway agents
MAX_ITERATIONS = 10


def run_agent(task: str, config: ToolsetConfig, session: Session) -> str:
    """
    Run an agent to completion on a given task.

    task    - the instruction to give the agent (plain English)
    config  - ToolsetConfig specifying which tools are available
    session - an active Session (provides sandbox_dir and logger)

    Returns the agent's final text answer.
    """
    client = anthropic.Anthropic()

    # Build the tool list — only include tools that are in the config's allowed list.
    # Claude only sees schemas for tools it's allowed to use.
    allowed_schemas = [
        TOOL_REGISTRY[name]["schema"]
        for name in config.allowed_tools
        if name in TOOL_REGISTRY
    ]

    # Message history — this is the agent's working memory.
    # Every user message, assistant response, tool call, and tool result
    # gets appended here and re-sent on the next API call.
    messages: list[dict] = [
        {"role": "user", "content": task}
    ]

    print(f"[agent] task: {task}")
    print(f"[agent] tools available: {[s['name'] for s in allowed_schemas]}")
    print()

    final_answer = ""

    for iteration in range(1, MAX_ITERATIONS + 1):
        print(f"[agent] --- iteration {iteration} ---")

        response = client.messages.create(
            model=AGENT_MODEL,
            max_tokens=4096,
            tools=allowed_schemas,
            messages=messages,
        )

        # Append the assistant's full response to history
        messages.append({"role": "assistant", "content": response.content})

        # Check the stop reason to decide what to do next
        if response.stop_reason == "end_turn":
            # Claude is done — extract the final text from the response
            final_answer = _extract_text(response.content)
            session.logger.log_final_answer(final_answer)
            print(f"[agent] done. final answer:\n{final_answer}")
            break

        elif response.stop_reason == "tool_use":
            # Claude wants to call one or more tools.
            # Collect all tool_use blocks in this response and execute them.
            tool_results = []

            for block in response.content:
                if block.type != "tool_use":
                    continue

                tool_name = block.name
                tool_inputs = block.input

                print(f"[agent] tool call: {tool_name}({tool_inputs})")
                session.logger.log_tool_call(tool_name, tool_inputs)

                # Look up and call the tool function
                result = _dispatch_tool(tool_name, tool_inputs, session.sandbox_dir)

                print(f"[agent] tool result: {result[:120]}{'...' if len(result) > 120 else ''}")
                session.logger.log_tool_result(tool_name, result)

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": result,
                })

            # Send all tool results back as a user message so Claude can continue
            messages.append({"role": "user", "content": tool_results})

        else:
            # Unexpected stop reason — log it and bail
            error_msg = f"Unexpected stop reason: {response.stop_reason}"
            session.logger.log_error(error_msg)
            print(f"[agent] ERROR: {error_msg}")
            break

    else:
        # Loop hit MAX_ITERATIONS without finishing
        msg = f"Agent hit iteration limit ({MAX_ITERATIONS}) without completing the task."
        session.logger.log_error(msg)
        print(f"[agent] ERROR: {msg}")
        final_answer = msg

    return final_answer


def _dispatch_tool(tool_name: str, tool_inputs: dict, sandbox_dir: str) -> str:
    """
    Look up a tool by name in the registry and call it with the given inputs.
    All tools receive sandbox_dir as an extra kwarg for path enforcement.
    Returns the result as a string.
    """
    if tool_name not in TOOL_REGISTRY:
        return f"ERROR: Unknown tool '{tool_name}'. This tool is not registered."

    tool_fn = TOOL_REGISTRY[tool_name]["fn"]

    try:
        return tool_fn(**tool_inputs, sandbox_dir=sandbox_dir)
    except Exception as e:
        return f"ERROR: Tool '{tool_name}' raised {type(e).__name__}: {e}"


def _extract_text(content_blocks) -> str:
    """Pull plain text out of an assistant response's content blocks."""
    return "\n".join(
        block.text
        for block in content_blocks
        if hasattr(block, "text")
    ).strip()
