"""The three agents. Each runs as its own one-task crew so Python steps can sit between them.

Flow order: Deal Reviewer -> Rent Hacker (flagged listings only) -> Report Writer.
"""

from __future__ import annotations

import os
from typing import Any

from crewai import LLM, Agent, BaseLLM, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from deal_finder.crew.schemas import EmailNarrative, HackResult, ReviewResult, no_figures
from deal_finder.crew.tools import (
    GetCompsTool,
    GetDealRecordTool,
    GetFinalDealsTool,
    PriceHouseHackTool,
    PriceSuiteSplitTool,
)
from deal_finder.run_context import RunContext

# OpenRouter's Free Models Router: picks a free model that supports tools and structured output.
DEFAULT_MODEL = "openrouter/openrouter/free"


def make_llm() -> BaseLLM:
    """A fresh LLM per crew, so token usage is counted per step."""
    return LLM(model=os.getenv("LLM_MODEL", DEFAULT_MODEL), max_tokens=4096, temperature=0.2)


class _StepCrew:
    agents: list[BaseAgent]
    tasks: list[Task]
    agents_config = "config/agents.yaml"

    def __init__(self, ctx: RunContext, llm: BaseLLM | None = None, verbose: bool = False, **tool_deps: Any):
        self.ctx = ctx
        self.llm = llm or make_llm()
        self.verbose = verbose
        self.tool_deps = tool_deps


@CrewBase
class DealReviewCrew(_StepCrew):
    """Deal Reviewer: may only reject a deal or add a risk note."""

    tasks_config = "config/review_tasks.yaml"

    @agent
    def deal_reviewer(self) -> Agent:
        return Agent(
            config=self.agents_config["deal_reviewer"],  # type: ignore[index]
            llm=self.llm,
            tools=[GetDealRecordTool(self.ctx), GetCompsTool(self.ctx)],
            allow_delegation=False,
            max_iter=40,
            verbose=self.verbose,
        )

    @task
    def review_task(self) -> Task:
        return Task(
            config=self.tasks_config["review_task"],  # type: ignore[index]
            output_pydantic=ReviewResult,
            guardrail=no_figures,
            guardrail_max_retries=2,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=self.verbose)


@CrewBase
class RentHackerCrew(_StepCrew):
    """Rent Hacker: picks a strategy; Python prices it."""

    tasks_config = "config/hack_tasks.yaml"

    @agent
    def rent_hacker(self) -> Agent:
        allowed = self.tool_deps["allowed_ids"]
        client, fred = self.tool_deps["client"], self.tool_deps["fred"]
        return Agent(
            config=self.agents_config["rent_hacker"],  # type: ignore[index]
            llm=self.llm,
            tools=[PriceSuiteSplitTool(self.ctx, client, fred, allowed),
                   PriceHouseHackTool(self.ctx, client, fred, allowed)],
            allow_delegation=False,
            max_iter=20,
            verbose=self.verbose,
        )

    @task
    def hack_task(self) -> Task:
        return Task(
            config=self.tasks_config["hack_task"],  # type: ignore[index]
            output_pydantic=HackResult,
            guardrail=no_figures,
            guardrail_max_retries=2,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=self.verbose)


@CrewBase
class ReportWriterCrew(_StepCrew):
    """Report Writer: writes words only; the template inserts every number."""

    tasks_config = "config/writing_tasks.yaml"

    @agent
    def report_writer(self) -> Agent:
        return Agent(
            config=self.agents_config["report_writer"],  # type: ignore[index]
            llm=self.llm,
            tools=[GetFinalDealsTool(self.ctx)],
            allow_delegation=False,
            max_iter=10,
            verbose=self.verbose,
        )

    @task
    def writing_task(self) -> Task:
        return Task(
            config=self.tasks_config["writing_task"],  # type: ignore[index]
            output_pydantic=EmailNarrative,
            guardrail=no_figures,
            guardrail_max_retries=3,
        )

    @crew
    def crew(self) -> Crew:
        return Crew(agents=self.agents, tasks=self.tasks, process=Process.sequential, verbose=self.verbose)
