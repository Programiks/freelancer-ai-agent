"""The agent's "brain": short project summaries in Ukrainian and English (Google Gemini)."""
from __future__ import annotations

import logging
import time

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

from .freelancer import Project

log = logging.getLogger(__name__)

MAX_DESCRIPTION_CHARS = 3000  # long posts are cut: the summary needs the gist, and tokens cost limits


class Summary(BaseModel):
    """Structured output: the model must return exactly these fields (validated by pydantic)."""

    id: int
    uk: str = Field(description="Стисле резюме українською, 2-3 речення")
    en: str = Field(description="Short summary in English, 2-3 sentences")


SUMMARY_PROMPT = """You summarize freelance job posts for a freelancer.
For every project write a short summary (2-3 sentences, max ~350 characters each):
what exactly the client needs, key technologies, and any red flags (vague scope,
unrealistic budget, requests to work for free, contact outside the platform).
Give it in Ukrainian ("uk") and English ("en"). Return one item per project, keep the ids."""


def _project_block(p: Project) -> str:
    return (
        f"id: {p.id}\ntitle: {p.title}\ntype: {p.type}\nbudget: {p.budget_text()}\n"
        f"bids so far: {p.bid_count}\nskills: {', '.join(p.skills)}\n"
        f"description:\n{p.description[:MAX_DESCRIPTION_CHARS]}"
    )


class LLM:
    def __init__(self, api_key: str, models: list[str]):
        self._client = genai.Client(api_key=api_key)
        self._models = models  # tried in order: when one hits its free quota, the next one is used

    def _generate(self, system: str, prompt: str, schema):
        """Ask the models one by one; retry the same model once only if it was overloaded (503)."""
        last_error: Exception | None = None
        for model in self._models:
            for attempt in range(2):
                if attempt and not (isinstance(last_error, errors.APIError) and last_error.code == 503):
                    break
                if attempt:
                    time.sleep(5)
                try:
                    started = time.monotonic()
                    resp = self._client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system,
                            temperature=0.4,
                            response_mime_type="application/json",
                            response_schema=schema,  # Gemini returns JSON that matches the pydantic model
                        ),
                    )
                    log.info("Gemini %s: %.1f s", model, time.monotonic() - started)
                    if resp.parsed:
                        return resp.parsed
                    last_error = RuntimeError(f"{model}: empty answer")
                except errors.APIError as exc:
                    log.warning("Gemini %s: %s", model, exc)
                    last_error = exc
        raise RuntimeError(f"Gemini is unavailable: {last_error}")

    def summarize(self, projects: list[Project]) -> dict[int, Summary]:
        """One request for many projects at once, to save the free quota."""
        if not projects:
            return {}
        prompt = "\n\n---\n\n".join(_project_block(p) for p in projects)
        try:
            items: list[Summary] = self._generate(SUMMARY_PROMPT, prompt, list[Summary])
        except RuntimeError as exc:  # no summary is not a reason to lose the project: the card falls back
            log.error("Summaries failed: %s", exc)
            return {}
        return {s.id: s for s in items}
