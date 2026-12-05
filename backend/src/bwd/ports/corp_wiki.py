from typing import Protocol

from bwd.kernel.dtos import Sha256
from bwd.ports.common import Record


class WikiPageMeta(Record):
    page_id: str
    revision: str | None
    title: str
    url: str


class WikiPageContent(WikiPageMeta):
    content_sha256: Sha256
    raw_content: str


class WikiSearchHit(WikiPageMeta):
    snippet: str


class CorpWikiPort(Protocol):
    def list_pages(self, space_or_urls: list[str]) -> list[WikiPageMeta]: ...
    def get_page(self, page_id: str) -> WikiPageContent: ...
    def search_fallback(
        self, query: str, product_id: str, limit: int = 3
    ) -> list[WikiSearchHit]: ...
