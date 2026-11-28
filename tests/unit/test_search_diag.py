import urllib.request
import urllib.parse
from lxml.html import document_fromstring

def search_ddg_html(query: str, max_results: int = 5) -> list[dict]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read().decode("utf-8")
        tree = document_fromstring(html)
        results = []
        for r in tree.xpath('//div[contains(@class, "result__body")]')[:max_results]:
            title = "".join(r.xpath('.//a[contains(@class, "result__a")]//text()')).strip()
            snippet = "".join(r.xpath('.//a[contains(@class, "result__snippet")]//text()')).strip()
            raw_link = "".join(r.xpath('.//a[contains(@class, "result__a")]/@href')).strip()
            link = raw_link
            if "uddg=" in raw_link:
                try:
                    link = urllib.parse.unquote(raw_link.split("uddg=")[1].split("&")[0])
                except Exception:
                    pass
            if title:
                results.append({"title": title, "snippet": snippet, "link": link})
        return results

if __name__ == "__main__":
    results = search_ddg_html("latest AI news")
    print(f"Retrieved {len(results)} results:")
    for res in results:
        print(f"Title: {res['title']}\nSnippet: {res['snippet']}\nLink: {res['link']}\n")
