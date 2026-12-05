import hashlib
from pathlib import Path

from bwd.kernel.errors import NotFoundError
from bwd.ports.corp_wiki import WikiPageContent, WikiPageMeta, WikiSearchHit


class CorpWikiMock:
    def __init__(self, samples: Path) -> None:
        self._pages: dict[str, tuple[str, WikiPageContent]] = {}
        for path in sorted(samples.glob("*/wiki.md")):
            product = path.parent.name
            self.publish(
                product,
                f"wiki-{product}",
                "r1",
                path.read_text(),
                f"https://wiki.example.invalid/{product}",
            )

    def publish(
        self, product_id: str, page_id: str, revision: str | None, raw_content: str, url: str
    ) -> None:
        page = WikiPageContent(
            page_id=page_id,
            revision=revision,
            title=raw_content.partition("\n")[0].lstrip("# "),
            url=url,
            raw_content=raw_content,
            content_sha256=hashlib.sha256(raw_content.encode()).hexdigest(),
        )
        self._pages[page_id] = product_id, page

    def list_pages(self, space_or_urls: list[str]) -> list[WikiPageMeta]:
        return [
            WikiPageMeta(**page.model_dump(include=set(WikiPageMeta.model_fields)))
            for product, page in self._pages.values()
            if product in space_or_urls or page.url in space_or_urls
        ]

    def get_page(self, page_id: str) -> WikiPageContent:
        if page_id not in self._pages:
            raise NotFoundError("Unknown Wiki page")
        return self._pages[page_id][1]

    def search_fallback(self, query: str, product_id: str, limit: int = 3) -> list[WikiSearchHit]:
        hits = []
        for product, page in self._pages.values():
            if product == product_id and query.casefold() in page.raw_content.casefold():
                hits.append(
                    WikiSearchHit(
                        **page.model_dump(include=set(WikiPageMeta.model_fields)),
                        snippet=page.raw_content[:240],
                    )
                )
        return hits[: max(limit, 0)]
