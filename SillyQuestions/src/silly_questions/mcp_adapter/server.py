"""MCP tools of the memory subagent. Each tool maps 1:1 to a daemon operation.

Security: the adapter alone builds the daemon ``ctx``. ``actor`` is fixed when the server is built (from ``SQ_ACTOR``
set per agent), ``tool_use_id`` comes from the request meta and ``session_id`` from the environment; no tool
argument can set ``actor``, ``run_kind`` or ``tool_use_id``. Tool arguments and results are never logged (they
contain memory content).
"""

import os
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal

import anyio.to_thread
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from silly_questions.daemon.client import DaemonClient, DaemonError, DaemonUnavailable
from silly_questions.store.types import (
    HypothesisOutcome,
    Language,
    MappedBy,
    Outcome,
    Trust,
    Verifiability,
    Verification,
)

SERVER_NAME = "silly_questions"
ACTORS = frozenset({"memory", "curator"})
TOOL_USE_ID_META_KEY = "claudecode/toolUseId"  # undocumented Claude Code internal: may be missing
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"  # undocumented Claude Code internal: may be missing or stale

Occasion = Annotated[
    str,
    Field(
        description="What triggered this write: 'case:<id>' once the case exists, otherwise 'session:current'. "
        "The daemon stamps the real session itself."
    ),
]
Justification = Annotated[str, Field(description="Why this write is needed.")]
Evidence = Annotated[list[str], Field(description="Ids of sources, raw captures or cases that back this write.")]
OptionalEvidence = Annotated[
    list[str], Field(description="Ids of sources, raw captures or cases that back this write (may be empty).")
]
Categories = Annotated[list[str], Field(description="Category names.")]
ContextValues = Annotated[dict[str, Any], Field(description="Values of the question's parameters this applies to.")]


class DecompositionNode(BaseModel):
    question_id: str = Field(description="Id of a question asked while solving the task.")
    position: int = Field(description="Position in the task's question sequence, starting at 0.")
    parent_question_id: str | None = Field(default=None, description="Question this one was asked because of.")


def actor_from_env(env: Mapping[str, str]) -> str | None:
    """The configured actor (``SQ_ACTOR``), or ``None`` (writes refused) if it is missing or unknown."""
    actor = env.get("SQ_ACTOR")
    return actor if actor in ACTORS else None


def build_server(client_factory: Callable[[], DaemonClient], actor: str | None) -> MCPServer:
    """Build the MCP server. Without a known ``actor`` write tools return an error and read tools work."""
    known_actor = actor if actor in ACTORS else None
    server = MCPServer(SERVER_NAME)

    async def call(op: str, args: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            result = await anyio.to_thread.run_sync(lambda: client_factory().call(op, args, ctx))
        except DaemonUnavailable as exc:
            raise ToolError("memory service unavailable") from exc
        except DaemonError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
        return result if isinstance(result, dict) else {"id": result}

    def tool_use_id_of(mcp_ctx: Context) -> str | None:
        meta = mcp_ctx.request_context.meta
        tool_use_id = meta.get(TOOL_USE_ID_META_KEY) if meta is not None else None
        return tool_use_id if isinstance(tool_use_id, str) and tool_use_id else None

    async def write(
        op: str,
        args: dict[str, Any],
        mcp_ctx: Context,
        occasion: str,
        justification: str,
        evidence: list[str],
    ) -> dict[str, Any]:
        if known_actor is None:
            raise ToolError("writing is not permitted: no valid actor configured")
        daemon_ctx: dict[str, Any] = {
            "actor": known_actor,
            "occasion": occasion,
            "justification": justification,
            "evidence": evidence,
        }
        tool_use_id = tool_use_id_of(mcp_ctx)
        if tool_use_id is not None:
            daemon_ctx["tool_use_id"] = tool_use_id
        session_id = os.environ.get(SESSION_ENV)
        if session_id:
            daemon_ctx["session_id"] = session_id
        return await call(op, args, daemon_ctx)

    def with_session(args: dict[str, Any]) -> dict[str, Any]:
        session_id = os.environ.get(SESSION_ENV)
        return {**args, "session_id": session_id} if session_id else args

    # ---- read tools ----------------------------------------------------------------------------

    @server.tool()
    async def search(
        question: Annotated[str, Field(description="The question in natural language.")],
        context: Annotated[
            dict[str, Any], Field(description="Known parameter values, e.g. {'product': 'x'}; {} if none.")
        ],
        limit: Annotated[int, Field(ge=1, description="Maximum number of results.")],
        categories: Annotated[
            list[str] | None, Field(description="Restrict or boost results by category names.")
        ] = None,
    ) -> dict[str, Any]:
        """Search the memory for answers, cases and questions matching a question. Use before creating anything new."""
        args: dict[str, Any] = {"question": question, "context": context, "limit": limit}
        if categories is not None:
            args["categories"] = categories
        return await call("search", with_session(args))

    @server.tool()
    async def get(id: Annotated[str, Field(description="Id of a question, answer or case.")]) -> dict[str, Any]:
        """Read one question, answer or case in full, including its stats and evidence."""
        return await call("get", {"id": id})

    @server.tool()
    async def get_raw_evidence(
        capture_ids: Annotated[list[str] | None, Field(description="Raw capture ids to read.")] = None,
        case_id: Annotated[str | None, Field(description="Read all raw captures of this case.")] = None,
        max_chars: Annotated[int, Field(description="Total character budget across all excerpts.")] = 4000,
    ) -> dict[str, Any]:
        """Read raw transcript excerpts that back a case or answer. Give capture_ids and/or case_id."""
        args: dict[str, Any] = {"max_chars": max_chars}
        if capture_ids is not None:
            args["capture_ids"] = capture_ids
        if case_id is not None:
            args["case_id"] = case_id
        return await call("get_raw_evidence", args)

    @server.tool()
    async def get_session_evidence(ctx: Context) -> dict[str, Any]:
        """Return the raw-capture ids of the current session, so that claimed verification can be checked with
        get_raw_evidence and passed as raw_capture_ids / evidence."""
        tool_use_id = tool_use_id_of(ctx)
        return await call("session_evidence", with_session({}), {"tool_use_id": tool_use_id} if tool_use_id else None)

    @server.tool()
    async def lookup_terms(text: Annotated[str, Field(description="Text to scan for known terms.")]) -> dict[str, Any]:
        """Find known project terms (and their canonical target terms) occurring in a text."""
        return await call("lookup_terms", {"text": text})

    # ---- write tools ---------------------------------------------------------------------------

    @server.tool()
    async def map_alias(
        phrasing: Annotated[str, Field(description="A way of asking the question that is not yet mapped.")],
        question_id: Annotated[str, Field(description="The existing question this phrasing means.")],
        mapped_by: Annotated[MappedBy, Field(description="Who decided the mapping.")],
        confidence: Annotated[float, Field(ge=0, le=1, description="Confidence of the mapping, 0 to 1.")],
        occasion: Occasion,
        justification: Justification,
        ctx: Context,
        evidence: OptionalEvidence | None = None,
    ) -> dict[str, Any]:
        """Map a new phrasing to an existing question so future searches find it."""
        args = {"phrasing": phrasing, "question_id": question_id, "mapped_by": mapped_by, "confidence": confidence}
        return await write("map_alias", args, ctx, occasion, justification, evidence or [])

    @server.tool()
    async def create_question(
        template: Annotated[str, Field(description="Question text with {placeholders} for its parameters.")],
        params_schema: Annotated[dict[str, Any], Field(description="Schema of the placeholders; {} if none.")],
        categories: Categories,
        volatile: Annotated[bool, Field(description="True if answers go stale quickly (versions, prices, status).")],
        why_no_existing: Annotated[str, Field(description="Why no existing question fits; search first.")],
        occasion: Occasion,
        justification: Justification,
        ctx: Context,
        evidence: OptionalEvidence | None = None,
    ) -> dict[str, Any]:
        """Create a new canonical question. Only when search found no existing question that fits."""
        args = {
            "template": template,
            "params_schema": params_schema,
            "categories": categories,
            "volatile": volatile,
            "why_no_existing": why_no_existing,
        }
        return await write("create_question", args, ctx, occasion, justification, evidence or [])

    @server.tool()
    async def create_source(
        kind: Annotated[
            str,
            Field(
                description="Kind of source: 'own_execution', 'test' or 'human' (may be trusted), or e.g. "
                "'web_page', 'file', 'mail' (external content: trust must be low or unknown)."
            ),
        ],
        location: Annotated[str, Field(description="Where the source can be found: URL, path or reference.")],
        trust: Annotated[
            Trust,
            Field(
                description="How far the source can be trusted. high and medium are accepted only for kinds "
                "own_execution, test and human; every other kind needs low or unknown (answers citing those "
                "go to quarantine)."
            ),
        ],
        occasion: Occasion,
        justification: Justification,
        ctx: Context,
        evidence: OptionalEvidence | None = None,
    ) -> dict[str, Any]:
        """Register a source that an answer can cite. Returns its id."""
        args = {"kind": kind, "location": location, "trust": trust}
        return await write("create_source", args, ctx, occasion, justification, evidence or [])

    @server.tool()
    async def record_case(
        task: Annotated[str, Field(description="The task that was worked on.")],
        language: Annotated[Language, Field(description="Language of the task: de, en or und (undetermined).")],
        decomposition: Annotated[list[DecompositionNode], Field(description="Questions asked while solving the task.")],
        success_criterion: Annotated[str | None, Field(description="How success was judged; null if none was set.")],
        criterion_set_at: Annotated[str | None, Field(description="ISO 8601 time with zone when it was set; or null.")],
        verifiability: Annotated[Verifiability, Field(description="How the outcome can be verified.")],
        outcome: Annotated[Outcome, Field(description="Outcome of the task.")],
        verification: Annotated[
            Verification, Field(description="How the outcome was verified; logic/human need raw_capture_ids.")
        ],
        raw_capture_ids: Annotated[list[str], Field(description="Raw capture ids of the work; [] if none.")],
        categories: Categories,
        occasion: Occasion,
        justification: Justification,
        ctx: Context,
        evidence: OptionalEvidence | None = None,
        follows: Annotated[
            str | None, Field(description="Id of the case this task continues (a follow-up); null if it is a new task.")
        ] = None,
    ) -> dict[str, Any]:
        """Record a finished (or abandoned) task as a case, with the questions asked while solving it."""
        args: dict[str, Any] = {
            "task": task,
            "language": language,
            "decomposition": [node.model_dump() for node in decomposition],
            "success_criterion": success_criterion,
            "criterion_set_at": criterion_set_at,
            "verifiability": verifiability,
            "outcome": outcome,
            "verification": verification,
            "raw_capture_ids": raw_capture_ids,
            "categories": categories,
        }
        if follows is not None:
            args["follows"] = follows
        return await write("record_case", args, ctx, occasion, justification, evidence or [])

    @server.tool()
    async def record_hypothesis(
        case_id: Annotated[str, Field(description="The case this hypothesis was tried in.")],
        statement: Annotated[str, Field(description="The hypothesis.")],
        context_values: ContextValues,
        outcome: Annotated[HypothesisOutcome, Field(description="confirmed, refuted or open.")],
        suspected_cause: Annotated[str | None, Field(description="Required when refuted: the suspected real cause.")],
        occasion: Occasion,
        justification: Justification,
        evidence: Evidence,
        ctx: Context,
        question_id: Annotated[str | None, Field(description="The question this hypothesis answers.")] = None,
    ) -> dict[str, Any]:
        """Record a hypothesis tested during a case. Needs at least one evidence id."""
        args: dict[str, Any] = {
            "case_id": case_id,
            "statement": statement,
            "context_values": context_values,
            "outcome": outcome,
            "suspected_cause": suspected_cause,
        }
        if question_id is not None:
            args["question_id"] = question_id
        return await write("record_hypothesis", args, ctx, occasion, justification, evidence)

    @server.tool()
    async def record_answer(
        question_id: Annotated[str, Field(description="The question this answers.")],
        context_values: ContextValues,
        content: Annotated[str, Field(description="The answer.")],
        verification: Annotated[
            Verification, Field(description="How verified; logic/human need a raw capture id in evidence.")
        ],
        source_id: Annotated[str, Field(description="Id of the source (create_source) that backs the answer.")],
        occasion: Occasion,
        justification: Justification,
        evidence: Evidence,
        ctx: Context,
        valid_from: Annotated[str | None, Field(description="ISO 8601 time with zone from which it holds.")] = None,
        valid_to: Annotated[str | None, Field(description="ISO 8601 time with zone until which it holds.")] = None,
        supersedes: Annotated[str | None, Field(description="Id of the active answer this replaces.")] = None,
    ) -> dict[str, Any]:
        """Record an answer to a question. Needs evidence ids; search first so you do not duplicate an answer.

        Text containing a secret (key, token, password) is rejected: rephrase without it.
        """
        args: dict[str, Any] = {
            "question_id": question_id,
            "context_values": context_values,
            "content": content,
            "verification": verification,
            "source_id": source_id,
        }
        for name, value in (("valid_from", valid_from), ("valid_to", valid_to), ("supersedes", supersedes)):
            if value is not None:
                args[name] = value
        return await write("record_answer", args, ctx, occasion, justification, evidence)

    @server.tool()
    async def propose_term(
        source_term: Annotated[str, Field(description="Term as it appears in tasks.")],
        target_term: Annotated[str, Field(description="Canonical term it should be translated to.")],
        definition: Annotated[str, Field(description="What the term means.")],
        context: Annotated[str, Field(description="Where or when the term is used.")],
        occasion: Occasion,
        justification: Justification,
        ctx: Context,
        evidence: OptionalEvidence | None = None,
    ) -> dict[str, Any]:
        """Propose a project term for the glossary. It stays 'proposed' until reviewed."""
        args = {"source_term": source_term, "target_term": target_term, "definition": definition, "context": context}
        return await write("propose_term", args, ctx, occasion, justification, evidence or [])

    # ---- events --------------------------------------------------------------------------------

    @server.tool()
    async def record_usage_feedback(
        item_id: Annotated[str, Field(description="Id of the answer or case that was used.")],
        helped: Annotated[Literal["yes", "no", "neutral"], Field(description="Whether it helped.")],
        verification: Annotated[Verification, Field(description="How the effect was verified.")],
    ) -> dict[str, Any]:
        """Report whether a retrieved answer or case helped. Use after applying a search result."""
        args = {"item_id": item_id, "helped": helped, "verification": verification}
        return await call("record_usage_feedback", with_session(args))

    return server
