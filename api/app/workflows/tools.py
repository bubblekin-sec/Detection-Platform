"""Tools this platform offers to workflows. Each reads or proposes; none approves, writes rules or calls out."""

from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.models import Article
from app.profiles.compile import MAX_ARTICLE_CHARS
from workflow_engine import ToolContext, ToolError, ToolRegistry


class ArticleRef(BaseModel):
    article_id: int = Field(ge=1)


class ArticleContent(BaseModel):
    id: int
    title: str
    url: str
    published_at: datetime | None
    text: str  # at most MAX_ARTICLE_CHARS characters, as the pipeline sends to a model
    truncated: bool


def register_tools(registry: ToolRegistry, session_factory: sessionmaker[Session]) -> None:
    @registry.tool(
        name="get_article",
        description=f"One ingested article: title, URL, publication time and text (cut at {MAX_ARTICLE_CHARS} characters).",
        input_model=ArticleRef, output_model=ArticleContent, for_agents=True,
    )
    def get_article(given: ArticleRef, context: ToolContext) -> ArticleContent:
        with session_factory() as session:
            article = session.get(Article, given.article_id)
            if article is None:
                raise ToolError(f"Article {given.article_id} not found.")
            return ArticleContent(id=article.id, title=article.title, url=article.url, published_at=article.published_at,
                                  text=article.content_text[:MAX_ARTICLE_CHARS],
                                  truncated=len(article.content_text) > MAX_ARTICLE_CHARS)
