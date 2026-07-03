"""A minimal, real A2A agent — used only to test A2aAdapter against a live
server, since (unlike MCP) there is no generic, pip-installable reference
A2A agent to point at; every A2A agent is inherently a custom, task-specific
implementation. Built with the real a2a-sdk server components (AgentExecutor,
AgentCard, Starlette routes, uvicorn) — not a fake protocol — following the
pattern from the official a2a-sdk quickstart tutorial (a2a-protocol.org),
adapted into a "reverse text" agent instead of hello-world so a correct
response is trivial to assert on in tests.

Run directly:
    python -m tests.fixtures.reverse_text_agent --port 9999
"""

from __future__ import annotations

import argparse

import uvicorn
from a2a.helpers import get_message_text, new_task_from_user_message, new_text_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from a2a.types.a2a_pb2 import TaskState
from starlette.applications import Starlette


class ReverseTextAgent:
    async def invoke(self, text: str) -> str:
        return text[::-1]


class ReverseTextAgentExecutor(AgentExecutor):
    def __init__(self) -> None:
        self.agent = ReverseTextAgent()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.current_task:
            task = context.current_task
        else:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)

        task_updater = TaskUpdater(event_queue=event_queue, task_id=task.id, context_id=task.context_id)
        await task_updater.update_status(
            state=TaskState.TASK_STATE_WORKING,
            message=new_text_message("reversing..."),
        )

        query = get_message_text(context.message)
        result = await self.agent.invoke(query) if query else "No text input provided"

        await task_updater.add_artifact(parts=[new_text_part(text=result, media_type="text/plain")])
        await task_updater.update_status(
            state=TaskState.TASK_STATE_COMPLETED,
            message=new_text_message("done"),
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("Cancel is not supported.")


def build_app(port: int) -> Starlette:
    skill = AgentSkill(
        id="reverse_text",
        name="Reverse Text",
        description="Reverses the input text.",
        input_modes=["text/plain"],
        output_modes=["text/plain"],
        tags=["thinkingfabric-test-fixture"],
        examples=["hello"],
    )
    agent_card = AgentCard(
        name="Reverse Text Agent",
        description="A minimal real A2A agent used only to test ThinkingFabric's A2aAdapter.",
        version="0.1.0",
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True, extended_agent_card=True),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", url=f"http://127.0.0.1:{port}")],
        skills=[skill],
    )
    request_handler = DefaultRequestHandler(
        agent_executor=ReverseTextAgentExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    routes = []
    routes.extend(create_agent_card_routes(agent_card))
    routes.extend(create_jsonrpc_routes(request_handler, "/"))
    return Starlette(routes=routes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9999)
    args = parser.parse_args()
    uvicorn.run(build_app(args.port), host="127.0.0.1", port=args.port)
