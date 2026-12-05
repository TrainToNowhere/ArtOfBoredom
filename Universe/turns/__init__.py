"""turns — drive AI request turns with an honest context window.

One turn is: the runtime measures the conversation, tells the model how much
room it has, sends the request, runs any tool calls, and records everything.
The window is configurable, its fill level is checked before every request,
and compaction happens before the model runs out of room — not after.

Start with `make` or `make run`; see `make help`.
"""

__version__ = "0.1.0"
