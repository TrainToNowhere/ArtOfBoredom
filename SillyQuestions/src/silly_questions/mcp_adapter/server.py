"""MCP tools of the memory subagent. Each tool maps 1:1 to a daemon operation; ``record_report`` writes
everything a finished task leaves behind.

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
from pydantic import BaseModel, ConfigDict, Field

from silly_questions.daemon.client import DaemonClient, DaemonError, DaemonUnavailable
from silly_questions.store.types import (
    HypothesisOutcome,
    Language,
    MappedBy,
    Outcome,
    Stance,
    Trust,
    Verifiability,
    Verification,
)

SERVER_NAME = "silly_questions"
ACTORS = frozenset({"memory", "curator"})
TOOL_USE_ID_META_KEY = "claudecode/toolUseId"  # undocumented Claude Code internal: may be missing
LATER_SECTIONS = ("lessons", "lesson_evidence")  # a daemon started before they existed refuses them, even if empty
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"  # undocumented Claude Code internal: may be missing or stale

Occasion = Annotated[
    str,
    Field(
        description="What triggered this write: 'case:<id>' once the case exists, otherwise 'session:current'. "
        "The daemon stamps the real session itself."
    ),
]
Justification = Annotated[str, Field(description="Why this write is needed.")]
OptionalEvidence = Annotated[
    list[str], Field(description="Ids of sources, raw captures or cases that back this write (may be empty).")
]
Categories = Annotated[list[str], Field(description="Category names.")]
ContextValues = Annotated[dict[str, Any], Field(description="Values of the question's parameters this applies to.")]
SourceKind = Annotated[
    str,
    Field(
        description="Kind of source: 'own_execution', 'test' or 'human' (may be trusted), or e.g. "
        "'web_page', 'file', 'mail' (external content: trust must be low or unknown)."
    ),
]
SourceTrust = Annotated[
    Trust,
    Field(
        description="How far the source can be trusted. high and medium are accepted only for kinds "
        "own_execution, test and human; every other kind needs low or unknown (answers citing those "
        "go to quarantine)."
    ),
]


class _ReportEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field must fail instead of being dropped silently


class ReportQuestion(_ReportEntry):
    ref: str = Field(description="Your name for the new question, e.g. 'new:q1'; use it wherever a question is named.")
    template: str = Field(description="Question text with {placeholders} for its parameters.")
    params_schema: dict[str, Any] = Field(default_factory=dict, description="Schema of the placeholders; {} if none.")
    categories: Categories
    volatile: bool = Field(description="True if answers go stale quickly (versions, prices, status).")
    why_no_existing: str = Field(description="Why no existing question fits; search first.")
    justification: Justification


class ReportAlias(_ReportEntry):
    phrasing: str = Field(description="A way of asking the question that is not yet mapped.")
    question: str = Field(description="Id of the existing question this phrasing means, or a new question's ref.")
    confidence: float = Field(ge=0, le=1, description="Confidence of the mapping, 0 to 1.")
    justification: Justification


class ReportSource(_ReportEntry):
    ref: str = Field(description="Your name for the new source, e.g. 'new:s1'; answers use it as their source.")
    kind: SourceKind
    location: str = Field(description="Where the source can be found: URL, path or reference.")
    trust: SourceTrust
    justification: Justification


class ReportCaseQuestion(_ReportEntry):
    """One step of the solution path; user_input, parent_steps and parent_questions name all its origins, at
    least one."""

    step: int = Field(ge=1, description="Number of the step: 1, 2, 3, ... in the order of the list.")
    question: str = Field(description="Id of the question of this step, or a new question's ref.")
    asked: str = Field(description="The question as it was asked in this task, in English, with its actual values.")
    user_input: str | None = Field(
        default=None,
        description="Origin: the user's words that raised the question, quoted in the original language and cut to "
        "the deciding part.",
    )
    parent_steps: list[Annotated[int, Field(ge=1)]] = Field(
        default_factory=list,
        description="Origin: numbers of all earlier steps whose solutions led to this question, also if only together.",
    )
    parent_questions: list[str] = Field(
        default_factory=list,
        description="Origin: ids of the questions of the case named in follows whose solutions led to this question.",
    )
    known_items: list[str] = Field(
        default_factory=list, description="Ids of existing answers, cases or lessons that solved it; [] if none."
    )


class ReportCase(_ReportEntry):
    task: str = Field(description="The task that was worked on.")
    language: Language = Field(description="Language of the task: de, en or und (undetermined).")
    questions: list[ReportCaseQuestion] = Field(
        description="The solution path: every question in the order it came up, also those that led nowhere."
    )
    success_criterion: str | None = Field(description="How success was judged; null if none was set.")
    criterion_set_at: str | None = Field(default=None, description="ISO 8601 time with zone when it was set; or null.")
    verifiability: Verifiability = Field(description="How the outcome can be verified.")
    outcome: Outcome = Field(description="Outcome of the task.")
    verification: Verification = Field(
        description="How the outcome was verified. logic/human only if the check covered the result the user asked "
        "for; they need raw_capture_ids."
    )
    raw_capture_ids: list[str] = Field(description="Raw capture ids that back the verification; [] if none.")
    categories: Categories
    follows: str | None = Field(
        default=None, description="Id of the case this task continues (a follow-up); null if it is a new task."
    )
    justification: Justification


class ReportAnswer(_ReportEntry):
    step: int = Field(ge=1, description="Number of the step in case.questions that this solves.")
    source: str = Field(description="The source that backs the answer: id or ref.")
    context_values: ContextValues
    content: str = Field(description="The answer.")
    verification: Verification = Field(
        description="How verified. logic/human only if the check covered exactly this statement; they need "
        "raw_capture_ids of this answer (not taken from the case)."
    )
    raw_capture_ids: list[str] = Field(description="Raw capture ids that back this answer; [] if none.")
    valid_from: str | None = Field(default=None, description="ISO 8601 time with zone from which it holds.")
    valid_to: str | None = Field(default=None, description="ISO 8601 time with zone until which it holds.")
    supersedes: str | None = Field(default=None, description="Id of the active answer this replaces.")
    justification: Justification


class ReportHypothesis(_ReportEntry):
    statement: str = Field(description="The hypothesis.")
    context_values: ContextValues
    outcome: HypothesisOutcome = Field(description="confirmed, refuted or open.")
    suspected_cause: str | None = Field(default=None, description="Required when refuted: the suspected real cause.")
    step: int = Field(ge=1, description="Number of the step in case.questions that this was meant to solve.")
    raw_capture_ids: list[str] = Field(description="Raw capture ids that back the outcome; [] if none.")
    justification: Justification


class ReportLesson(_ReportEntry):
    """A rule for future cases that can turn out right or wrong: when condition, then content."""

    step: int = Field(ge=1, description="Number of the step in case.questions that this solves.")
    condition: str = Field(description="When the rule applies, so exact that a later case clearly meets it or not.")
    content: str = Field(description="What is expected then, so exact that a later case clearly shows it or not.")
    context_values: ContextValues
    base_rate: float = Field(
        gt=0, lt=1, description="How often the expectation comes true without the rule, 0 to 1; 0.5 if unknown."
    )
    derived_from: list[str] = Field(
        default_factory=list,
        description="Ids of the earlier cases that suggested the rule. The reported case is added. None of them "
        "counts as evidence.",
    )
    verification: Verification = Field(
        description="Who vouches for the wording: self, or human with raw_capture_ids. Whether the rule holds is "
        "calculated from later cases."
    )
    raw_capture_ids: list[str] = Field(description="Raw capture ids that back a human confirmation; [] if none.")
    supersedes: str | None = Field(
        default=None, description="Id of the active lesson this replaces; its evidence does not carry over."
    )
    justification: Justification


class ReportLessonEvidence(_ReportEntry):
    """What the reported case showed about a lesson that was stored before the case began."""

    lesson: str = Field(description="Id of the active lesson that the case tested.")
    stance: Stance = Field(description="Whether the expectation of the lesson came true.")
    began_at: str = Field(
        description="ISO 8601 time with zone when the tested situation began; must be later than the lesson."
    )
    verification: Verification = Field(
        description="How the outcome was verified. Only logic and human count; they need a raw capture from after "
        "began_at."
    )
    raw_capture_ids: list[str] = Field(description="Raw capture ids that show the outcome; [] if none.")
    justification: Justification


class ReportFeedback(_ReportEntry):
    item_id: str = Field(description="Id of the answer, case or lesson that was used.")
    helped: Literal["yes", "no", "neutral"] = Field(description="Whether it helped.")
    verification: Verification = Field(description="How the effect was verified.")


class TaskReport(_ReportEntry):
    """One tool argument for all sections, because the MCP SDK drops unknown top-level arguments silently."""

    case: ReportCase = Field(description="The finished (or abandoned) task.")
    questions: list[ReportQuestion] = Field(
        default_factory=list, description="New questions; only when search found none that fits."
    )
    aliases: list[ReportAlias] = Field(
        default_factory=list, description="New phrasings of existing questions, so search finds them."
    )
    sources: list[ReportSource] = Field(default_factory=list, description="New sources that the answers cite.")
    answers: list[ReportAnswer] = Field(
        default_factory=list, description="Knowledge gained; search first so you do not duplicate it."
    )
    hypotheses: list[ReportHypothesis] = Field(default_factory=list, description="Hypotheses tested during the task.")
    lessons: list[ReportLesson] = Field(
        default_factory=list, description="New rules for future cases; search first so you do not duplicate one."
    )
    lesson_evidence: list[ReportLessonEvidence] = Field(
        default_factory=list, description="What this case showed about lessons, also when it contradicts them."
    )
    feedback: list[ReportFeedback] = Field(
        default_factory=list, description="Whether the memory items used for the task helped."
    )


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
        fields = {"occasion": occasion, "justification": justification, "evidence": evidence}
        return await send_write(op, args, mcp_ctx, fields)

    async def send_write(op: str, args: dict[str, Any], mcp_ctx: Context, fields: dict[str, Any]) -> dict[str, Any]:
        """Call a write with the identity of this tool call plus the ``ctx`` fields the operation needs."""
        if known_actor is None:
            raise ToolError("writing is not permitted: no valid actor configured")
        daemon_ctx: dict[str, Any] = {"actor": known_actor, **fields}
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
        """Search the memory for answers, lessons, cases and questions matching a question. Use before creating anything
        new.
        Results are short excerpts, best first (… marks a cut); read the promising ones in full with get.
        A question with quarantined_answers has been answered, but only from sources that are not trusted."""
        args: dict[str, Any] = {"question": question, "context": context, "limit": limit}
        if categories is not None:
            args["categories"] = categories
        return await call("search", with_session(args))

    @server.tool()
    async def get(id: Annotated[str, Field(description="Id of a question, answer, case or lesson.")]) -> dict[str, Any]:
        """Read one question, answer, case or lesson in full, including its stats and evidence."""
        return await call("get", {"id": id})

    @server.tool()
    async def get_raw_evidence(
        capture_ids: Annotated[list[str] | None, Field(description="Raw capture ids to read.")] = None,
        case_id: Annotated[str | None, Field(description="Read all raw captures of this case.")] = None,
        max_chars: Annotated[
            int, Field(ge=1, description="Total character budget across all excerpts (at most 20000 per call).")
        ] = 4000,
        offset: Annotated[
            int | None,
            Field(
                ge=0,
                description="Where to continue: next_offset of the previous call with the same ids, or the offset of "
                "a match together with only its capture id. Not together with contains.",
            ),
        ] = None,
        contains: Annotated[
            list[str] | None,
            Field(
                min_length=1,
                max_length=6,
                description="Texts to search for (case-insensitive), e.g. a command and a line of its output. Each is "
                "searched on its own and gets the same share of max_chars.",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Read compact transcript excerpts that back a case or answer. Give capture_ids and/or case_id.

        Look for a check with contains first, all texts in one call. Per text you get the number of hits and the best
        ones: results and what the user typed before mere claims, then the newest. A tool call comes together with its
        result; long texts are shortened around the match ('[…]'). Many hits: use a more specific text. Without
        contains you read page by page.
        """
        args: dict[str, Any] = {"max_chars": max_chars}
        if capture_ids is not None:
            args["capture_ids"] = capture_ids
        if case_id is not None:
            args["case_id"] = case_id
        if offset is not None:
            args["offset"] = offset
        if contains is not None:
            args["contains"] = contains
        return await call("get_raw_evidence", args)

    @server.tool()
    async def get_session_evidence(ctx: Context) -> dict[str, Any]:
        """Return the raw-capture ids of the current session, so that claimed verification can be checked with
        get_raw_evidence and passed as raw_capture_ids."""
        tool_use_id = tool_use_id_of(ctx)
        return await call("session_evidence", with_session({}), {"tool_use_id": tool_use_id} if tool_use_id else None)

    @server.tool()
    async def lookup_terms(text: Annotated[str, Field(description="Text to scan for known terms.")]) -> dict[str, Any]:
        """Find known project terms (and their canonical target terms) occurring in a text."""
        return await call("lookup_terms", {"text": text})

    # ---- write tools ---------------------------------------------------------------------------

    @server.tool()
    async def record_report(
        report: Annotated[TaskReport, Field(description="The case with everything learned from it.")], ctx: Context
    ) -> dict[str, Any]:
        """Write a whole task report in one call. Returns the new ids.

        All or nothing: if an entry is rejected, nothing is stored and the error names the entry; correct it and send
        the whole report again. A warning means that the report is stored: do not send it again.
        Text containing a secret (key, token, password) is rejected: rephrase without it.
        """
        sections = report.model_dump()
        for name in LATER_SECTIONS:
            if not sections[name]:
                del sections[name]
        return await send_write("record_report", sections, ctx, {})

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

    return server
