"""Tools this platform offers to workflows. Each reads or proposes; none approves, writes rules or calls out."""

from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.models import Article
from workflow_engine import ToolContext, ToolError, ToolRegistry


class ArticleRef(BaseModel):
    article_id: int = Field(ge=1)


class ArticleContent(BaseModel):
    id: int
    title: str
    url: str
    published_at: datetime | None
    text: str


def register_tools(registry: ToolRegistry, session_factory: sessionmaker[Session]) -> None:
    @registry.tool(
        name="get_article", description="One ingested article: title, URL, publication time and full text.",
        input_model=ArticleRef, output_model=ArticleContent,
    )
    def get_article(given: ArticleRef, context: ToolContext) -> ArticleContent:
        with session_factory() as session:
            article = session.get(Article, given.article_id)
            if article is None:
                raise ToolError(f"Article {given.article_id} not found.")
            return ArticleContent(id=article.id, title=article.title, url=article.url,
                                  published_at=article.published_at, text=article.content_text)
