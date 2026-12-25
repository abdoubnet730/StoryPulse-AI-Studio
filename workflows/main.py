"""Zero-key Render Workflows starter for StoryPulse.

Demonstrates durable steps, sleep, task invocation, retries, and fallback.
This is an isolated workflow service; it does not modify the StoryPulse web app.
"""
from __future__ import annotations

from render import FlowContext, Retry, TaskContext, Workflows
from render.workflows import StepError

app = Workflows()
STEP_RETRY = Retry(max_retries=2, wait_duration_ms=500, backoff_scaling=2.0)
TASK_RETRY = Retry(max_retries=2, wait_duration_ms=1000, backoff_scaling=2.0)


def collect_sample_sources(topic: str) -> list[dict[str, str]]:
    """Deterministic source collection; no API key or external request required."""
    return [
        {"source": "channel_strategy", "note": f"Audience angle and positioning for {topic}"},
        {"source": "story_format", "note": f"Possible hook, narrative arc, and episode structure for {topic}"},
        {"source": "quality_check", "note": "Separate verified facts from hypotheses; avoid fabricated claims."},
    ]


@app.task(retry=TASK_RETRY)
def analyze_sources(
    ctx: TaskContext, topic: str, sources: list[dict[str, str]]
) -> list[str]:
    """Isolated analysis task invoked by the durable flow."""
    return [
        f"{item['source']}: {item['note']} (topic: {topic})"
        for item in sources
    ]


def fallback_analysis(topic: str) -> list[str]:
    return [f"Fallback analysis for {topic}: validate audience fit, originality, and factual accuracy."]


def synthesize_report(topic: str, findings: list[str]) -> dict:
    return {
        "topic": topic,
        "mode": "zero-key-demo",
        "finding_count": len(findings),
        "summary": f'Research brief for "{topic}"',
        "findings": findings,
        "next_step": "A human reviews the brief before it becomes a channel idea or production job.",
    }


@app.flow
async def research_agent(ctx: FlowContext, topic: str) -> dict:
    """Checkpointed flow: collect -> durable wait -> isolated task -> synthesis."""
    sources = await ctx.step(
        "collect_sample_sources", collect_sample_sources, topic, retry=STEP_RETRY
    )
    await ctx.sleep("10s")
    try:
        findings = await ctx.invoke(analyze_sources, topic, sources)
    except StepError:
        findings = await ctx.step("fallback_analysis", fallback_analysis, topic)
    return await ctx.step("synthesize_report", synthesize_report, topic, findings)


if __name__ == "__main__":
    app.start()
