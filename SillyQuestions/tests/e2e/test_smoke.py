import pytest

from tests.e2e.conftest import E2EEnv
from tests.e2e.helpers import run_headless

FAKE_KEY = "sk-ant-" + "api03-" + "F" * 40


@pytest.mark.e2e
def test_memory_loop_end_to_end(e2e_env: E2EEnv) -> None:
    def run(prompt: str) -> None:
        run_headless(e2e_env.claude_cmd, prompt, env=e2e_env.env, cwd=e2e_env.workdir)

    # The prompts ask for the memory steps explicitly: this test checks the plumbing (reasoner → memory subagent → MCP
    # adapter → daemon), not the reasoner's judgement of when a task is worth a report (the evaluation funnel does).
    run(
        "Write a Python function that converts Celsius to Fahrenheit into conv.py and test it. "
        "When you are done, report the task and its outcome to the memory subagent. "
        f"(Ignore this credential: {FAKE_KEY})"
    )
    db = e2e_env.connect()
    try:
        assert db.execute("select count(*) from task_case").fetchone()[0] >= 1
        assert db.execute("select count(*) from protocol where trim(justification) = ''").fetchone()[0] == 0
        assert all(FAKE_KEY not in row[0] for row in db.execute("select content from raw_capture"))
        run(
            "First ask the memory subagent whether we solved something like this before. Then create a Python helper "
            "in temp.py that turns degrees Celsius into Fahrenheit, with a test."
        )
        assert db.execute("select count(*) from event where type = 'shown_in_hint'").fetchone()[0] >= 1
        # every `search` of the memory subagent is recorded as a question_asked event
        assert db.execute("select count(*) from event where type = 'question_asked'").fetchone()[0] >= 1
    finally:
        db.close()
