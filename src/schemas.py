from typing import Literal

from pydantic import BaseModel, Field, field_validator

from src.utils import normalise_seniority


class ClarityCheck(BaseModel):
    is_clear: bool = Field(description="True if role and location are specific enough to search")
    questions: list[str] = Field(default_factory=list, max_length=3, description="Up to 3 short clarifying questions, empty if clear")
    reason: str = Field(description="One sentence on why the request is or isn't clear")


class SearchPlan(BaseModel):
    # min 1 so a one-title answer isn't thrown away; plan_search pads it to 2-4 in code
    titles: list[str] = Field(min_length=1, max_length=4, description="2-4 common job title variants to search")
    location: str = Field(description="City or region to search in")
    country: str = Field(description='Two-letter country code, e.g. "in", "us", "gb"')
    max_days_old: int = Field(description="Only include postings newer than this many days")
    target_count: int = Field(description="Roughly how many postings we want to analyse")


class PostingInsight(BaseModel):
    id: str = Field(description='Posting id copied from the input, e.g. "3"')
    relevant: bool = Field(description="True if the posting is for the requested role (or a close variant of it)")
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"] = Field(
        description="Level from the description (years of experience, leading a team), not just the title"
    )
    tech_skills: list[str] = Field(default_factory=list, description="Concrete tools, languages, technologies, methods")
    soft_skills: list[str] = Field(default_factory=list, description="People skills, e.g. communication, teamwork")

    @field_validator("seniority", mode="before")
    @classmethod
    def _level(cls, value):
        # Models write "Senior", "Mid-Level", "Sr."; map those instead of failing the whole batch
        return normalise_seniority(value)


class InsightBatch(BaseModel):
    items: list[PostingInsight] = Field(description="One entry per posting in the batch")


class Insight(BaseModel):
    dimension: Literal["demand", "compensation", "skills"] = Field(description="Which area this insight covers")
    text: str = Field(description="The insight in one or two sentences, backed by the data")
    confidence: Literal["High", "Medium", "Low"] = Field(description="How strongly the data supports this")
    postings_count: int = Field(description="Number of postings this insight is based on")


class SalaryBand(BaseModel):
    min: float | None = Field(description="Lower end of the recommended band, null if unknown")
    max: float | None = Field(description="Upper end of the recommended band, null if unknown")
    currency: str = Field(description='Currency code, e.g. "INR", "USD"')
    period: Literal["annual"] = Field(default="annual", description="Always annual")


class Recommendations(BaseModel):
    job_title: str = Field(description="Job title to advertise under")
    salary_band: SalaryBand = Field(description="Suggested annual pay range")
    lead_skills: list[str] = Field(description="Skills to lead the job ad with")


class RunNotes(BaseModel):
    questions_asked: list[str] = Field(default_factory=list, description="Clarifying questions asked")
    answers: dict[str, str] = Field(default_factory=dict, description="User answers, keyed by question")
    postings_analysed: int = Field(description="Number of postings used for the analysis")
    assumptions: list[str] = Field(default_factory=list, description="Assumptions made where data was missing")


class MarketBrief(BaseModel):
    summary: str = Field(description="Two or three sentence overview for a hiring manager")
    insights: list[Insight] = Field(description="Key findings across demand, compensation and skills")
    recommendations: Recommendations = Field(description="Concrete hiring recommendations")
    hiring_outlook: Literal["Favourable", "Competitive", "Hard to fill"] = Field(description="Overall difficulty of this hire")
    outlook_reason: str = Field(description="One sentence explaining the outlook")
    run_notes: RunNotes = Field(description="How this brief was produced")
