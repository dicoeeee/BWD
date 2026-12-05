from bwd.ports.corp_wiki import WikiPageContent, WikiPageMeta, WikiSearchHit


class EnterpriseCorpWiki:
    def list_pages(self, space_or_urls: list[str]) -> list[WikiPageMeta]:
        raise NotImplementedError("EnterpriseCorpWiki is not configured")

    def get_page(self, page_id: str) -> WikiPageContent:
        raise NotImplementedError("EnterpriseCorpWiki is not configured")

    def search_fallback(self, query: str, product_id: str, limit: int = 3) -> list[WikiSearchHit]:
        raise NotImplementedError("EnterpriseCorpWiki is not configured")
