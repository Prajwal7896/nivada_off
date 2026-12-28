import json
import logging
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.routing import APIRoute
from fastapi.responses import FileResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from starlette.concurrency import run_in_threadpool

from backend.app.assistant.agent import (
    AssistantConfigurationError,
    AssistantProviderError,
    create_agent_graph,
    response_text,
    summarize_conversation,
    MAX_HISTORY_TURNS,
)
from backend.app.assistant.memory import MAX_TURNS, conversation_store
from backend.app.assistant.schemas import (
    AssistantChatRequest,
    AssistantChatResponse,
    ComplaintDraftOutput,
)
from backend.app.assistant.security import citizen_id_from_session, verify_citizen
from backend.app.security.rate_limit import limiter

logger = logging.getLogger(__name__)
class AssistantBodyLimitRoute(APIRoute):
    """Enforce the assistant request limit before FastAPI parses its body."""

    def get_route_handler(self):
        original_handler = super().get_route_handler()

        async def limited_handler(request: Request):
            if (
                request.method == "POST"
                and request.url.path == "/api/user/assistant/chat"
            ):
                raw_length = request.headers.get("content-length")
                if raw_length:
                    try:
                        declared_length = int(raw_length)
                    except (TypeError, ValueError):
                        declared_length = 0

                    if declared_length > MAX_REQUEST_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail={
                                "code": "request_too_large",
                                "message": "That message is too large. Please shorten it and try again.",
                            },
                        )

                original_receive = request.receive
                received_bytes = 0

                async def limited_receive():
                    nonlocal received_bytes
                    message = await original_receive()

                    if message["type"] == "http.request":
                        received_bytes += len(message.get("body", b""))
                        if received_bytes > MAX_REQUEST_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail={
                                    "code": "request_too_large",
                                    "message": "That message is too large. Please shorten it and try again.",
                                },
                            )

                    return message

                request = Request(request.scope, limited_receive)

            return await original_handler(request)

        return limited_handler


router = APIRouter(
    tags=["Citizen Assistant"],
    route_class=AssistantBodyLimitRoute,
)
MAX_REQUEST_BYTES = 16 * 1024
FRONTEND_PAGE = Path(__file__).resolve().parents[3] / "frontend" / "user" / "assistant.html"


def _require_citizen(request: Request) -> int:
    user_id = citizen_id_from_session(request)
    if not verify_citizen(user_id):
        raise HTTPException(status_code=403, detail={
            "code": "citizen_access_required",
            "message": "The assistant is available to citizen accounts only.",
        })
    return user_id


@router.get("/user/assistant")
async def assistant_page(request: Request):
    await run_in_threadpool(_require_citizen, request)
    return FileResponse(FRONTEND_PAGE)


@router.post("/api/user/assistant/chat", response_model=AssistantChatResponse)
@limiter.limit("10/minute")
async def assistant_chat(request: Request, payload: AssistantChatRequest):
    user_id = await run_in_threadpool(_require_citizen, request)
    conversation_id: UUID = payload.conversation_id or uuid4()
    context = await conversation_store.load_context(user_id, conversation_id)
    summary = context["summary"]
    history = context["turns"]

    messages = [
        HumanMessage(content=item["content"]) if item["role"] == "user"
        else AIMessage(content=item["content"])
        for item in history[-MAX_HISTORY_TURNS:]
    ]
    messages.append(HumanMessage(content=payload.message.strip()))

    try:
        graph = create_agent_graph(
            user_id,
            conversation_summary=summary,
        )
        result = await graph.ainvoke(
            {"messages": messages},
            config={"recursion_limit": 6},
        )
    except AssistantConfigurationError as exc:
        raise HTTPException(status_code=503, detail={
            "code": "assistant_not_configured",
            "message": "The assistant is not available right now.",
        }) from exc
    except AssistantProviderError as exc:
        status = 504 if "timed out" in str(exc).casefold() else 503
        raise HTTPException(status_code=status, detail={
            "code": "assistant_provider_unavailable",
            "message": str(exc),
        }) from exc
    except Exception as exc:
        logger.warning("Assistant graph failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail={
            "code": "assistant_request_failed",
            "message": "I couldn't complete that request right now. Please try again.",
        }) from exc

    final = result.get("messages", [])[-1] if result.get("messages") else None
    answer = response_text(final) if final is not None else "I couldn't find a reliable answer."
    complaint_draft = None
    for item in reversed(result.get("messages", [])):
        if isinstance(item, ToolMessage) and item.name == "prepare_complaint_draft":
            try:
                tool_result = json.loads(item.content)
                if tool_result.get("valid") is True:
                    complaint_draft = ComplaintDraftOutput.model_validate(
                        tool_result["draft"]
                    )
            except (ValueError, TypeError, KeyError):
                logger.warning("Assistant returned an invalid complaint draft")
            break

    new_history = history + [
        {"role": "user", "content": payload.message.strip()[:2000]},
        {"role": "assistant", "content": answer},
    ]

    if len(new_history) > MAX_TURNS:
        older_turns = new_history[:-MAX_HISTORY_TURNS]
        recent_turns = new_history[-MAX_HISTORY_TURNS:]

        try:
            updated_summary = await summarize_conversation(
                summary,
                older_turns,
            )
        except AssistantProviderError:
            # Keep the current exchange even when compression is unavailable.
            # Older turns fall out of the bounded window, while the last
            # successful summary remains intact.
            logger.warning(
                "Assistant history compression failed; retaining recent turns."
            )
            await conversation_store.save_context(
                user_id,
                conversation_id,
                summary,
                recent_turns,
            )
        else:
            await conversation_store.save_context(
                user_id,
                conversation_id,
                updated_summary,
                recent_turns,
            )
    else:
        await conversation_store.save_context(
            user_id,
            conversation_id,
            summary,
            new_history,
        )
    return AssistantChatResponse(
        conversation_id=conversation_id,
        response=answer,
        complaint_draft=complaint_draft,
    )



