"""
app/tools/web_search.py - Unified Web Search & Verification Engine (Phase 4 Task E1).

Key Features:
1. Single authoritative web search module eliminating scraper duplication across tools.py and research_engine.py.
2. DuckDuckGo HTML parser with detection of captchas, rate limits, and empty block pages.
3. Keyless encyclopedic fallback via Wikipedia Search & Summary API:
   - Fixed host allow-list: en.wikipedia.org only.
   - Descriptive User-Agent per Wikimedia policy (no secrets or personal info).
   - Polite rate-limiting, 5s timeout, and query cache.
   - Used when DDG fails or query is encyclopedic.
   - Honest labelling: "Web search is blocked; using Wikipedia only".
   - Warning if non-encyclopedic query is handled via Wikipedia fallback.
4. SSRF-safe fetch guard:
   - Re-validates every redirect hop (max 3 hops).
   - Prohibits loopback, private RFC1918, link-local, cloud metadata, and invalid schemes.
   - Fails closed on DNS errors or security violations.
5. Citation Grounding:
   - Evaluates claim sentences against cited source passages via token overlap + number/entity matching.
   - Flags weakly supported or unsupported claims honestly.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from lxml.html import document_fromstring

from app.core.network_security import is_safe_url

logger = logging.getLogger("jarvis-web-search")

# ── User-Agent & Allowed Hosts ────────────────────────────────────
WIKIMEDIA_USER_AGENT = "JARVIS-Assistant/1.0 (https://github.com/JARVIS; personal-ai-assistant; open-source-assistant) python-urllib/3.14"
DDG_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

WIKIPEDIA_ALLOWED_HOSTS: Set[str] = {"en.wikipedia.org"}

# Stopwords for lexical token matching in citation grounding
STOPWORDS: Set[str] = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are",
    "aren't", "as", "at", "be", "because", "been", "before", "being", "below", "between", "both",
    "but", "by", "can", "can't", "cannot", "could", "couldn't", "did", "didn't", "do", "does",
    "doesn't", "doing", "don't", "down", "during", "each", "few", "for", "from", "further", "had",
    "hadn't", "has", "hasn't", "have", "haven't", "having", "he", "he'd", "he'll", "he's", "her",
    "here", "here's", "hers", "herself", "him", "himself", "his", "how", "how's", "i", "i'd",
    "i'll", "i'm", "i've", "if", "in", "into", "is", "isn't", "it", "it's", "its", "itself",
    "let's", "me", "more", "most", "mustn't", "my", "myself", "no", "nor", "not", "of", "off",
    "on", "once", "only", "or", "other", "ought", "our", "ours", "ourselves", "out", "over", "own",
    "same", "shan't", "she", "she'd", "she'll", "she's", "should", "shouldn't", "so", "some", "such",
    "than", "that", "that's", "the", "their", "theirs", "them", "themselves", "then", "there",
    "there's", "these", "they", "they'd", "they'll", "they're", "they've", "this", "those", "through",
    "to", "too", "under", "until", "up", "very", "was", "wasn't", "we", "we'd", "we'll", "we're",
    "we've", "were", "weren't", "what", "what's", "when", "when's", "where", "where's", "which",
    "while", "who", "who's", "whom", "why", "why's", "with", "won't", "would", "wouldn't", "you",
    "you'd", "you'll", "you're", "you've", "your", "yours", "yourself", "yourselves",
}

# Patterns indicating real-time, non-encyclopedic queries
NON_ENCYCLOPEDIC_PATTERNS = [
    re.compile(r"\b(?:stock\s+price|share\s+price|crypto|bitcoin|btc|eth|market\s+price)\b", re.IGNORECASE),
    re.compile(r"\b(?:weather\s+today|current\s+weather|forecast\s+today|temperature\s+now)\b", re.IGNORECASE),
    re.compile(r"\b(?:breaking\s+news|latest\s+news|today's\s+news|live\s+score|match\s+score)\b", re.IGNORECASE),
    re.compile(r"\b(?:near\s+me|open\s+now|store\s+hours|directions\s+to|restaurant|movie\s+timings)\b", re.IGNORECASE),
]

ENCYCLOPEDIC_PATTERNS = [
    re.compile(r"^(?:what\s+is|what\s+are|define|explain|who\s+was|who\s+is|history\s+of)\b", re.IGNORECASE),
    re.compile(r"\b(?:algorithm|theory|protocol|theorem|architecture|datasheet|biography)\b", re.IGNORECASE),
]

# Captcha and block keywords in DuckDuckGo HTML
DDG_BLOCK_SIGNALS = [
    "anomaly-modal",
    "anomaly-detector",
    "challenge",
    "please verify you are human",
    "bot detection",
    "unusual traffic",
    "rate limit exceeded",
    "captcha",
]


class SearchBlockedError(Exception):
    """Raised when search engine returns captcha, rate-limiting, or an access block."""
    pass


class SSRFValidationError(Exception):
    """Raised when safe-fetch detects a prohibited host, IP, or redirect hop."""
    pass


@dataclass
class SearchResult:
    title: str
    snippet: str
    link: str
    source: str = "duckduckgo"

    def to_dict(self) -> Dict[str, str]:
        return {
            "title": self.title,
            "snippet": self.snippet,
            "link": self.link,
            "source": self.source,
        }


@dataclass
class SearchResponse:
    query: str
    results: List[SearchResult] = field(default_factory=list)
    provider_used: str = "duckduckgo"
    is_fallback: bool = False
    notice: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "results": [r.to_dict() for r in self.results],
            "provider_used": self.provider_used,
            "is_fallback": self.is_fallback,
            "notice": self.notice,
            "error": self.error,
        }


# ── In-Memory Cache for Wikipedia Queries ─────────────────────────
_wiki_cache: Dict[str, Tuple[float, List[SearchResult]]] = {}
_wiki_cache_ttl = 600  # 10 minutes
_last_wiki_request_time = 0.0
_wiki_rate_limit_interval = 0.1  # 100ms polite throttle


def _validate_url_security(url: str, allowed_hosts: Optional[Set[str]] = None) -> urllib.parse.ParseResult:
    """Validate scheme, hostname, allowlist, and SSRF security before fetching."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SSRFValidationError(f"Prohibited URL scheme: {parsed.scheme}")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise SSRFValidationError("Missing hostname in URL")

    if allowed_hosts is not None and hostname not in allowed_hosts:
        raise SSRFValidationError(
            f"Host '{hostname}' is not in the required allow-list: {sorted(list(allowed_hosts))}"
        )

    safe, reason = is_safe_url(url)
    if not safe:
        raise SSRFValidationError(f"SSRF violation on '{url}': {reason}")

    return parsed


def _fetch_url_hop(
    opener: urllib.request.OpenerDirector,
    current_url: str,
    headers: Dict[str, str],
    timeout: float,
    max_bytes: int,
) -> Tuple[Optional[Tuple[str, int, str]], Optional[str], Optional[int]]:
    """Fetch a single HTTP hop. Returns ((content, status, url), redirect_location, error_code)."""
    req = urllib.request.Request(current_url, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = resp.status or 200
            raw = resp.read(max_bytes)
            encoding = resp.headers.get_content_charset() or "utf-8"
            return (raw.decode(encoding, errors="replace"), status, current_url), None, None
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            location = e.headers.get("Location")
            if not location:
                raise SSRFValidationError("Redirect response missing Location header")
            return None, location, None
        return ("", e.code, current_url), None, None


# ── SSRF-Safe Fetch Guard ──────────────────────────────────────────
def safe_fetch_url(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 5.0,
    max_redirects: int = 3,
    allowed_hosts: Optional[Set[str]] = None,
    max_bytes: int = 250_000,
) -> Tuple[str, int, str]:
    """
    Executes an HTTP GET with strict safety verification on EVERY redirect hop.
    - Scheme must be http or https.
    - Host and resolved IPs are verified safe via network_security.is_safe_url.
    - Optional allowed_hosts enforced strictly on initial URL and all redirect targets.
    - Max redirects bounded (default 3 hops). Fails closed.
    Returns (body_text, status_code, effective_url).
    """
    current_url = url.strip()
    hops = 0

    req_headers = headers.copy() if headers else {}
    if "User-Agent" not in req_headers:
        req_headers["User-Agent"] = DDG_USER_AGENT

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirectHandler)

    while hops <= max_redirects:
        _validate_url_security(current_url, allowed_hosts=allowed_hosts)
        result, location, _ = _fetch_url_hop(opener, current_url, req_headers, timeout, max_bytes)
        if result is not None:
            return result
        if location:
            hops += 1
            if hops > max_redirects:
                raise SSRFValidationError(f"Exceeded max redirects ({max_redirects})")
            current_url = urllib.parse.urljoin(current_url, location)
            continue

    raise SSRFValidationError(f"Exceeded max redirect hops ({max_redirects})")


# ── DuckDuckGo HTML Scraper & Block Detection ──────────────────────
def detect_ddg_block(html_content: str, status_code: int = 200) -> bool:
    """Detects whether DuckDuckGo returned a rate limit, captcha, or bot challenge."""
    if status_code in (403, 429):
        return True
    if not html_content:
        return False

    lower = html_content.lower()
    for signal in DDG_BLOCK_SIGNALS:
        if signal in lower:
            return True
    return False


def search_duckduckgo_html(query: str, max_results: int = 5) -> List[SearchResult]:
    """
    Primary DuckDuckGo HTML search implementation.
    Raises SearchBlockedError if blocked, rate-limited, or challenged by captcha.
    """
    clean_q = query.strip()
    if not clean_q:
        return []

    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(clean_q)
    headers = {
        "User-Agent": DDG_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }

    try:
        html_body, status, _ = safe_fetch_url(url, headers=headers, timeout=8.0, max_redirects=3)
    except SSRFValidationError as e:
        raise SearchBlockedError(f"Security validation blocked DuckDuckGo request: {e}")
    except Exception as e:
        raise SearchBlockedError(f"DuckDuckGo connection error: {e}")

    if detect_ddg_block(html_body, status):
        raise SearchBlockedError("DuckDuckGo returned rate-limit or captcha challenge")

    if status != 200:
        raise SearchBlockedError(f"DuckDuckGo returned HTTP {status}")

    try:
        tree = document_fromstring(html_body)
    except Exception as e:
        logger.debug(f"[web_search] Error parsing DDG HTML: {e}")
        return []

    results: List[SearchResult] = []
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

        if title and link:
            results.append(SearchResult(title=title, snippet=snippet, link=link, source="duckduckgo"))

    return results


# ── Wikipedia Search & Summary API (Keyless Fallback Provider) ─────
def search_wikipedia(query: str, max_results: int = 3) -> List[SearchResult]:
    """
    Encyclopedic fallback provider using Wikimedia English REST and Action APIs.
    - Fixed host allowlist: en.wikipedia.org only.
    - Descriptive User-Agent per Wikimedia policy.
    - Polite rate-limiting and query caching.
    - Returns structured passages (title, extract snippet, canonical link).
    """
    global _last_wiki_request_time

    clean_q = re.sub(
        r"^(?:research|compare|explain|what\s+is|what\s+are|define|who\s+was|who\s+is|history\s+of)\s+",
        "",
        query.strip(),
        flags=re.IGNORECASE,
    ).strip(" .!?")

    if not clean_q:
        clean_q = query.strip()

    cache_key = clean_q.lower()
    now = time.time()

    # Check cache
    if cache_key in _wiki_cache:
        timestamp, cached_results = _wiki_cache[cache_key]
        if now - timestamp < _wiki_cache_ttl:
            return cached_results

    # Polite rate limit: ensure at least 100ms since last request
    elapsed = now - _last_wiki_request_time
    if elapsed < _wiki_rate_limit_interval:
        time.sleep(_wiki_rate_limit_interval - elapsed)
    _last_wiki_request_time = time.time()

    headers = {
        "User-Agent": WIKIMEDIA_USER_AGENT,
        "Accept": "application/json",
    }

    results: List[SearchResult] = []

    # 1. Try Summary API for direct article match
    summary_url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(clean_q.replace(" ", "_"))
    try:
        body, status, _ = safe_fetch_url(
            summary_url,
            headers=headers,
            timeout=5.0,
            max_redirects=3,
            allowed_hosts=WIKIPEDIA_ALLOWED_HOSTS,
        )
        if status == 200:
            data = json.loads(body)
            extract = data.get("extract", "").strip()
            if extract and data.get("type") != "disambiguation":
                page_url = (
                    data.get("content_urls", {}).get("desktop", {}).get("page")
                    or f"https://en.wikipedia.org/wiki/{urllib.parse.quote(clean_q.replace(' ', '_'))}"
                )
                results.append(SearchResult(
                    title=data.get("title", clean_q),
                    snippet=extract,
                    link=page_url,
                    source="wikipedia",
                ))
                _wiki_cache[cache_key] = (time.time(), results)
                return results
    except Exception as e:
        logger.debug(f"[web_search] Wikipedia summary fetch error: {e}")

    # 2. Fallback to Action Search API if direct summary wasn't found or was disambiguation
    search_url = (
        "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch="
        + urllib.parse.quote(clean_q)
        + f"&utf8=&format=json&srlimit={max_results}"
    )

    try:
        body, status, _ = safe_fetch_url(
            search_url,
            headers=headers,
            timeout=5.0,
            max_redirects=3,
            allowed_hosts=WIKIPEDIA_ALLOWED_HOSTS,
        )
        if status == 200:
            data = json.loads(body)
            search_items = data.get("query", {}).get("search", [])
            for item in search_items[:max_results]:
                t = item.get("title", "")
                raw_snip = item.get("snippet", "")
                # Strip HTML tags from snippet
                clean_snip = re.sub(r"<[^>]+>", "", raw_snip).strip()
                clean_snip = html.unescape(clean_snip)
                page_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(t.replace(' ', '_'))}"
                if t and clean_snip:
                    results.append(SearchResult(
                        title=t,
                        snippet=clean_snip,
                        link=page_url,
                        source="wikipedia",
                    ))
    except Exception as e:
        logger.debug(f"[web_search] Wikipedia search API error: {e}")

    _wiki_cache[cache_key] = (time.time(), results)
    return results


# ── Query Classification ──────────────────────────────────────────
def is_likely_non_encyclopedic(query: str) -> bool:
    """True if the query appears to ask about breaking news, live weather, real-time prices, or local store hours."""
    clean = query.strip()
    return any(p.search(clean) for p in NON_ENCYCLOPEDIC_PATTERNS)


def is_encyclopedic_query(query: str) -> bool:
    """True if the query is an encyclopedic, conceptual, or historical inquiry."""
    clean = query.strip()
    return any(p.search(clean) for p in ENCYCLOPEDIC_PATTERNS)


# ── Unified Search Orchestration ──────────────────────────────────
def unified_web_search(query: str, max_results: int = 5) -> SearchResponse:
    """
    Single unified entrypoint for search across JARVIS:
    1. If query is strictly encyclopedic, try DuckDuckGo first, falling back to Wikipedia.
    2. If DuckDuckGo fails (captcha, rate limit, empty, error), falls back to Wikipedia with honest label.
    3. If query is non-encyclopedic and falls back to Wikipedia, adds incomplete-coverage warning.
    4. If both fail, reports clear error.
    """
    clean_q = query.strip()
    if not clean_q:
        return SearchResponse(query="", error="Empty search query")

    ddg_error: Optional[str] = None
    results: List[SearchResult] = []

    # 1. Primary: DuckDuckGo HTML
    try:
        results = search_duckduckgo_html(clean_q, max_results=max_results)
    except SearchBlockedError as e:
        ddg_error = str(e)
        logger.warning(f"[web_search] DuckDuckGo blocked for '{clean_q}': {e}")
    except Exception as e:
        ddg_error = f"DuckDuckGo error: {e}"
        logger.warning(f"[web_search] DuckDuckGo search failed for '{clean_q}': {e}")

    if results:
        return SearchResponse(
            query=clean_q,
            results=results,
            provider_used="duckduckgo",
            is_fallback=False,
        )

    # 2. Fallback: Wikipedia Search & Summary API
    logger.info(f"[web_search] Engaging Wikipedia fallback for '{clean_q}'. Reason: {ddg_error or 'No DDG results'}")
    try:
        wiki_results = search_wikipedia(clean_q, max_results=min(max_results, 3))
    except Exception as e:
        logger.error(f"[web_search] Wikipedia fallback failed: {e}")
        wiki_results = []

    if wiki_results:
        notice = "Web search is blocked; using Wikipedia only."
        if is_likely_non_encyclopedic(clean_q):
            notice += " Note: Wikipedia-only results may be incomplete for this recent/non-encyclopedic query."

        return SearchResponse(
            query=clean_q,
            results=wiki_results,
            provider_used="wikipedia",
            is_fallback=True,
            notice=notice,
        )

    # 3. Both failed
    error_msg = "Search blocked: unable to retrieve results from web search or encyclopedic fallback."
    if ddg_error:
        error_msg += f" (DDG: {ddg_error})"
    return SearchResponse(
        query=clean_q,
        results=[],
        provider_used="none",
        is_fallback=True,
        error=error_msg,
    )


# ── Citation Grounding Engine ──────────────────────────────────────
@dataclass
class GroundingResult:
    claim: str
    is_supported: bool
    status: str  # "supported" | "unsupported"
    score: float
    missing_elements: List[str] = field(default_factory=list)
    reason: str = ""


def _tokenize_text(text: str) -> Set[str]:
    """Extract lowercased alphanumeric words excluding common stopwords."""
    words = re.findall(r"\b[a-zA-Z0-9_\-\.]{2,}\b", text.lower())
    return {w for w in words if w not in STOPWORDS}


def _extract_numbers_and_entities(text: str) -> List[str]:
    """Extract numbers, percentages, dates, and capitalized proper nouns, ignoring citation tags like [1]."""
    # Strip citation tags like [1], [2], [Source 1] so source IDs are not treated as factual claim numbers
    clean = re.sub(r"\[(?:Source\s+)?\d+\]", "", text)
    nums = re.findall(r"\b\d+(?:\.\d+)?%?\b", clean)
    # Capitalized entity tokens (excluding start of sentence if possible)
    entities = re.findall(r"\b[A-Z][a-zA-Z0-9_\-]{2,}\b", clean)
    # Deduplicate while preserving order
    seen = set()
    res = []
    for item in nums + entities:
        low = item.lower()
        if low not in seen and low not in STOPWORDS:
            seen.add(low)
            res.append(item)
    return res


def ground_claim(claim: str, source_text: str, threshold: float = 0.35) -> GroundingResult:
    """
    Verifies a factual claim against a cited source passage.
    - Computes token overlap between claim and source passage.
    - Verifies that numbers and key entities mentioned in claim exist in source passage.
    - If overlap is below threshold or numbers are missing, marks as 'unsupported'.
    """
    c_tokens = _tokenize_text(claim)
    if not c_tokens:
        return GroundingResult(
            claim=claim,
            is_supported=True,
            status="supported",
            score=1.0,
            reason="Trivial or punctuation-only statement",
        )

    s_tokens = _tokenize_text(source_text)
    overlap = c_tokens.intersection(s_tokens)
    overlap_score = len(overlap) / len(c_tokens)

    # Check numbers and proper nouns
    critical_items = _extract_numbers_and_entities(claim)
    s_lower = source_text.lower()
    missing = [item for item in critical_items if item.lower() not in s_lower]

    # Rule: If any specific number in claim is absent from source, it cannot be supported
    has_missing_number = any(re.match(r"^\d+", m) for m in missing)

    if has_missing_number:
        return GroundingResult(
            claim=claim,
            is_supported=False,
            status="unsupported",
            score=overlap_score,
            missing_elements=missing,
            reason=f"Numerical claim missing from source: {missing}",
        )

    if overlap_score < threshold or len(missing) > max(1, len(critical_items) // 2):
        return GroundingResult(
            claim=claim,
            is_supported=False,
            status="unsupported",
            score=overlap_score,
            missing_elements=missing,
            reason=f"Weak lexical grounding (score {overlap_score:.2f} < {threshold})",
        )

    return GroundingResult(
        claim=claim,
        is_supported=True,
        status="supported",
        score=overlap_score,
        missing_elements=[],
        reason="Claim grounded by source passage",
    )


def ground_report_claims(
    claims: List[str],
    source_passages: Dict[str, str],
    threshold: float = 0.35,
) -> Tuple[List[str], int, int]:
    """
    Validates a list of claim strings against a mapping of source ID/key to passage text.
    Extracts citation tags like [1] or [Source 1], looks up corresponding passage,
    and appends '[unsupported]' to any weakly grounded claim.
    Returns (annotated_claims, supported_count, total_count).
    """
    annotated: List[str] = []
    supported_count = 0

    for claim in claims:
        # Match citations like [1], [2], [1, 2], [Source 1]
        c_matches = re.findall(r"\[(?:Source\s+)?(\d+)\]", claim)
        if not c_matches:
            # No citation: if it makes a factual assertion, mark unsupported
            annotated.append(f"{claim} [unsupported]")
            continue

        claim_supported = True
        for cid in c_matches:
            passage = source_passages.get(cid) or source_passages.get(int(cid) if cid.isdigit() else cid)
            if not passage:
                claim_supported = False
                break
            result = ground_claim(claim, passage, threshold=threshold)
            if not result.is_supported:
                claim_supported = False
                break

        if claim_supported:
            supported_count += 1
            annotated.append(claim)
        else:
            if "[unsupported]" not in claim:
                annotated.append(f"{claim} [unsupported]")
            else:
                annotated.append(claim)

    return annotated, supported_count, len(claims)
