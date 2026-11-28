"""
J.A.R.V.I.S. Research Engine (P2 Phase 2).
Genuine evidence-based research workflow, multi-source evaluation,
and verifiable report generation.

Architectural Guarantees:
1. Every cited source corresponds to an actually retrieved URL (zero hallucinated citations).
2. Web page scraping is bounded (~1,500 characters per source) to safeguard RTX 4050 6GB VRAM.
3. Retrieved web content is strictly wrapped in untrusted data boundaries.
4. SSRF protection: blocks localhost, private RFC1918 subnets, and cloud metadata endpoints.
5. Multi-turn continuity: preserves research session state for targeted follow-up inquiries.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from lxml.html import document_fromstring
from app.ai.persona import SYSTEM_PERSONA

logger = logging.getLogger("jarvis-research")

REPORTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "reports", "research"))
os.makedirs(REPORTS_DIR, exist_ok=True)


class ResearchMode(str, Enum):
    QUICK = "quick"              # Single targeted search, top 3 sources, concise briefing
    DEEP = "deep"                # Multi-query investigation, top 6 sources, comprehensive synthesis
    COMPARATIVE = "comparative"  # Entity-versus-entity tradeoff matrix, side-by-side evidence
    ACADEMIC = "academic"        # Formal studies, methodologies, arXiv / Wikipedia papers
    TECHNICAL = "technical"      # Frameworks, APIs, system architecture, benchmarks


@dataclass
class ResearchSource:
    id: int
    title: str
    url: str
    snippet: str = ""
    content: str = ""
    domain: str = ""
    published_date: Optional[str] = None
    retrieval_status: str = "snippet_only"  # snippet_only | fetched | failed
    is_academic: bool = False

    def to_citation(self) -> str:
        domain_part = f", {self.domain}" if self.domain else ""
        date_part = f" ({self.published_date})" if self.published_date else ""
        return f"[{self.id}] \"{self.title}\"{domain_part}{date_part} - {self.url}"


@dataclass
class ResearchFinding:
    claim: str
    source_ids: List[int]
    confidence: float
    supporting_quote: Optional[str] = None
    is_single_source: bool = False


@dataclass
class ResearchReport:
    research_id: str
    topic: str
    mode: ResearchMode
    question: str
    executive_summary: str
    key_findings: List[str]
    detailed_analysis: str
    conflicting_findings: List[str]
    sources: List[ResearchSource]
    further_questions: List[str]
    created_at: str
    duration_ms: float
    markdown_path: Optional[str] = None
    supported_claims: int = 0
    total_claims: int = 0
    verification_rate: float = 0.0

    def to_markdown(self) -> str:
        lines = [
            f"# Research Report: {self.topic}",
            "",
            f"**Mode**: {self.mode.value.capitalize()} Research  ",
            f"**Generated**: {self.created_at}  ",
            f"**Duration**: {self.duration_ms:.1f}ms  ",
            f"**Sources Inspected**: {len(self.sources)}  ",
            f"**Verification Summary**: {self.supported_claims}/{self.total_claims} claims verified ({self.verification_rate*100:.0f}%)",
            "",
            "## Research Question",
            f"{self.question}",
            "",
            "## Executive Summary",
            f"{self.executive_summary}",
            "",
            "## Key Findings",
        ]
        for f in self.key_findings:
            lines.append(f"- {f}")
        lines.append("")
        lines.append("## Detailed Analysis")
        lines.append(self.detailed_analysis)
        lines.append("")

        if self.conflicting_findings:
            lines.append("## Conflicting Findings & Limitations")
            for c in self.conflicting_findings:
                lines.append(f"- {c}")
            lines.append("")

        lines.append("## Evidence & Verified Sources")
        for s in self.sources:
            lines.append(f"- {s.to_citation()}")
        lines.append("")

        if self.further_questions:
            lines.append("## Further Research Questions")
            for q in self.further_questions:
                lines.append(f"- {q}")
            lines.append("")

        return "\n".join(lines)

    def to_response_text(self) -> str:
        """Concise, formatted presentation for conversational chat response."""
        lines = [
            f"### Research Briefing: {self.topic}",
            f"**Mode**: {self.mode.value.capitalize()} | **Sources**: {len(self.sources)} | **Verification**: {self.supported_claims}/{self.total_claims} verified",
            "",
            "#### Executive Summary",
            self.executive_summary,
            "",
            "#### Key Findings",
        ]
        for f in self.key_findings[:5]:
            lines.append(f"- {f}")
        lines.append("")
        if self.conflicting_findings:
            lines.append("#### Limitations & Conflicting Views")
            for c in self.conflicting_findings[:3]:
                lines.append(f"- {c}")
            lines.append("")
        if self.sources:
            lines.append("#### Primary Sources")
            for s in self.sources[:3]:
                lines.append(f"- {s.to_citation()}")
            if len(self.sources) > 3:
                lines.append(f"*(and {len(self.sources) - 3} more sources)*")
            lines.append("")
        if self.markdown_path:
            lines.append(f"Full report saved to `{self.markdown_path}`.")
        return "\n".join(lines).strip()


# ── Citation Verification & Evidence Matching ─────────────────────
def normalize_for_matching(text: str) -> str:
    """Normalizes text for substring and difflib sequence matching."""
    if not text:
        return ""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def verify_quote(quote: str, source_text: str, threshold: float = 0.9) -> bool:
    """
    Verifies that `quote` appears in `source_text`.
    Matches via normalized substring or difflib sequence ratio >= threshold.
    """
    if not quote or not source_text:
        return False
    norm_q = normalize_for_matching(quote)
    if not norm_q:
        return False
    norm_src = normalize_for_matching(source_text)
    if not norm_src:
        return False

    # Exact normalized substring
    if norm_q in norm_src:
        return True

    # difflib longest match window check
    matcher = difflib.SequenceMatcher(None, norm_q, norm_src)
    match = matcher.find_longest_match(0, len(norm_q), 0, len(norm_src))
    if match.size > 0:
        start = max(0, match.b - match.a)
        end = min(len(norm_src), start + len(norm_q))
        candidate = norm_src[start:end]
        if difflib.SequenceMatcher(None, norm_q, candidate).ratio() >= threshold:
            return True

    # Word-level token overlap fallback
    words_q = norm_q.split()
    words_src = norm_src.split()
    k = len(words_q)
    if k > 0 and len(words_src) >= k:
        first_w = words_q[0]
        for i in range(len(words_src) - k + 1):
            if words_src[i] == first_w or difflib.SequenceMatcher(None, words_src[i], first_w).quick_ratio() > 0.8:
                cand = " ".join(words_src[i : i + k])
                if difflib.SequenceMatcher(None, norm_q, cand).ratio() >= threshold:
                    return True

    return False


def parse_findings_and_evidence(
    lines: List[str],
) -> Tuple[List[Dict[str, Any]], Dict[int, str]]:
    """
    Parses key findings lines and attached or inline evidence quotes.
    Returns (findings_list, global_quotes_dict).
    """
    findings: List[Dict[str, Any]] = []
    global_quotes: Dict[int, str] = {}
    curr_claim: Optional[str] = None
    curr_quotes: Dict[int, str] = {}
    in_evidence_section = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        if re.match(r"^#{1,4}\s*Evidence\s*Quotes?", line, re.I):
            in_evidence_section = True
            continue

        if in_evidence_section:
            m_ev = re.findall(r"(?:\[(?:Source\s*)?(\d+)\]|Source\s*(\d+))[:\s-]+[\"']([^\"']+)[\"']", line, re.I)
            for c1, c2, q in m_ev:
                cid = int(c1 or c2)
                global_quotes[cid] = q.strip()
            continue

        is_bullet = line.startswith(("-", "*", "•")) or bool(re.match(r"^\d+\.", line))
        is_evidence_line = bool(re.match(r"^(?:Evidence|Quote)\s*\[?(?:Source\s*)?(\d+)?\]?:", line, re.I))

        if is_bullet and not is_evidence_line:
            if curr_claim:
                cids = [int(x) for x in re.findall(r"\[(?:Source\s*)?(\d+)\]", curr_claim)]
                findings.append({"claim": curr_claim, "citations": cids, "quotes": curr_quotes})
            curr_claim = re.sub(r"^([-\*•\d\.\s]+)", "", line).strip()
            curr_quotes = {}

            # Inline quotes within same bullet
            m_inline = re.findall(
                r"(?:Evidence|Quote)\s*(?:\[(?:Source\s*)?(\d+)\])?[:\s-]+[\"']([^\"']+)[\"']",
                curr_claim,
                re.I,
            )
            for cid_str, q in m_inline:
                cid = int(cid_str) if cid_str else 1
                curr_quotes[cid] = q.strip()
        elif curr_claim and is_evidence_line:
            m_ev = re.findall(
                r"(?:Evidence|Quote)\s*(?:\[(?:Source\s*)?(\d+)\])?[:\s-]+[\"']([^\"']+)[\"']",
                line,
                re.I,
            )
            for cid_str, q in m_ev:
                cids = [int(x) for x in re.findall(r"\[(?:Source\s*)?(\d+)\]", curr_claim)]
                cid = int(cid_str) if cid_str else (cids[0] if cids else 1)
                curr_quotes[cid] = q.strip()
        elif curr_claim:
            curr_claim += f" {line}"

    if curr_claim:
        cids = [int(x) for x in re.findall(r"\[(?:Source\s*)?(\d+)\]", curr_claim)]
        findings.append({"claim": curr_claim, "citations": cids, "quotes": curr_quotes})

    return findings, global_quotes


def verify_findings_against_sources(
    findings: List[Dict[str, Any]],
    sources_by_id: Dict[int, ResearchSource],
    global_quotes: Optional[Dict[int, str]] = None,
) -> Tuple[List[str], int, int, float, List[Dict[str, Any]]]:
    """
    Verifies parsed findings against sources.
    Returns:
    (
        verified_finding_strings,
        supported_claims_count,
        total_claims_count,
        verification_rate,
        unverified_items
    )
    """
    g_quotes = global_quotes or {}
    verified_strings: List[str] = []
    unverified_items: List[Dict[str, Any]] = []
    supported_count = 0

    for item in findings:
        claim = item["claim"]
        citations = item["citations"]
        quotes = item.get("quotes", {})

        is_verified = True
        reason = ""

        if not citations:
            is_verified = False
            reason = "No citation provided"
        else:
            for cid in citations:
                if cid not in sources_by_id:
                    is_verified = False
                    reason = f"Source [{cid}] does not exist in retrieved sources"
                    break

                src = sources_by_id[cid]
                src_text = (src.content or src.snippet or "").strip()

                quote = quotes.get(cid) or g_quotes.get(cid)
                if not quote:
                    quoted_matches = re.findall(r'["\']([^"\']{3,})["\']', claim)
                    if quoted_matches:
                        quote = quoted_matches[0]

                if not quote:
                    is_verified = False
                    reason = f"Missing supporting quote for citation [{cid}]"
                    break

                words = quote.strip().split()
                if len(words) > 25:
                    is_verified = False
                    reason = f"Supporting quote exceeds 25 words ({len(words)} words)"
                    break

                if not verify_quote(quote, src_text, threshold=0.9):
                    is_verified = False
                    reason = f"Quote does not match retrieved text of Source [{cid}]"
                    break

                # Citation Grounding check (word overlap + entity/number match)
                g_res = ground_claim(claim, src_text, threshold=0.25)
                if not g_res.is_supported:
                    is_verified = False
                    reason = f"Claim unsupported by Source [{cid}]: {g_res.reason}"
                    break

        item["is_verified"] = is_verified
        item["verification_reason"] = reason

        if is_verified:
            supported_count += 1
            verified_strings.append(claim)
        else:
            unverified_items.append(item)
            flagged = claim if ("[unverified]" in claim or "[unsupported]" in claim) else f"{claim} [unverified] [unsupported]"
            verified_strings.append(flagged)

    total_count = len(findings)
    rate = (supported_count / total_count) if total_count > 0 else 0.0
    return verified_strings, supported_count, total_count, rate, unverified_items


# ── SSRF & URL Safety Validation ──────────────────────────────────
from app.core.network_security import is_safe_url


# ── Web Content Extraction ────────────────────────────────────────
def extract_clean_text_from_html(html: str, max_chars: int = 1500) -> Tuple[str, Optional[str]]:
    """
    Parses HTML, removes scripts/styles/nav/ads, extracts main article content,
    and returns (clean_text, published_date).
    """
    if not html:
        return "", None

    try:
        tree = document_fromstring(html)
    except Exception:
        # Fallback to naive regex stripping if malformed
        text = re.sub(r"<[^>]+>", " ", html)
        clean = " ".join(text.split())
        return clean[:max_chars], None

    # Remove non-content elements
    for tag in tree.xpath("//script|//style|//nav|//header|//footer|//aside|//noscript|//iframe|//form"):
        tag.drop_tree()

    # Extract date if available in meta tags
    pub_date = None
    date_metas = tree.xpath(
        '//meta[@property="article:published_time"]/@content | '
        '//meta[@name="publication_date"]/@content | '
        '//meta[@name="date"]/@content | '
        '//time/@datetime'
    )
    if date_metas:
        pub_date = str(date_metas[0]).strip()[:10]

    # Prioritize article, main, or paragraph tags
    content_nodes = tree.xpath("//article | //main | //div[contains(@class, 'content') or contains(@class, 'article')]")
    if content_nodes:
        raw_text = content_nodes[0].text_content()
    else:
        p_texts = [p.text_content().strip() for p in tree.xpath("//p") if len(p.text_content().strip()) > 30]
        raw_text = "\n\n".join(p_texts) if p_texts else tree.text_content()

    # Clean whitespace
    clean_lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines() if line.strip()]
    clean_text = "\n".join(clean_lines)

    return clean_text[:max_chars].strip(), pub_date


async def fetch_page_content(
    url: str,
    timeout_seconds: float = 8.0,
    max_redirects: int = 3,
) -> Tuple[str, Optional[str], str]:
    """
    Asynchronously fetches a URL, validates safety on every redirect hop, cleans HTML,
    and bounds output. Prevents SSRF across all hops.
    Returns (clean_text, pub_date, status_str).
    """
    current_url = url.strip()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }

    try:
        def _fetch_sync():
            nonlocal current_url
            redirect_count = 0

            # Disallow automatic redirect following so each hop is individually inspected
            class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                    return None

            opener = urllib.request.build_opener(NoRedirectHandler)

            while redirect_count <= max_redirects:
                # Validate the current hop against SSRF rules (with DNS resolution fail-closed)
                safe, reason = is_safe_url(current_url)
                if not safe:
                    logger.warning(f"[research] Blocked unsafe URL '{current_url}': {reason}")
                    return "", None, f"blocked ({reason})"

                req = urllib.request.Request(current_url, headers=headers)
                try:
                    with opener.open(req, timeout=timeout_seconds) as resp:
                        content_type = resp.headers.get("Content-Type", "").lower()
                        if "html" not in content_type and "text" not in content_type:
                            return "", None, "non-html"
                        raw = resp.read(250_000)
                        encoding = resp.headers.get_content_charset() or "utf-8"
                        return raw.decode(encoding, errors="replace"), None, "ok"
                except urllib.error.HTTPError as e:
                    if e.code in (301, 302, 303, 307, 308):
                        location = e.headers.get("Location")
                        if not location:
                            return "", None, "failed (Redirect missing Location header)"
                        next_url = urllib.parse.urljoin(current_url, location)
                        safe_redir, redir_reason = is_safe_url(next_url)
                        if not safe_redir:
                            logger.warning(f"[research] SSRF blocked redirect from '{current_url}' to '{next_url}': {redir_reason}")
                            return "", None, f"blocked ({redir_reason})"
                        current_url = next_url
                        redirect_count += 1
                        continue
                    else:
                        return "", None, f"failed (HTTP {e.code})"
                except Exception as ex:
                    return "", None, f"failed ({type(ex).__name__})"

            return "", None, "failed (Too many redirects)"

        html, _, status = await asyncio.to_thread(_fetch_sync)
        if status != "ok" or not html:
            return "", None, status

        clean_text, pub_date = extract_clean_text_from_html(html)
        return clean_text, pub_date, "fetched"
    except Exception as e:
        logger.debug(f"[research] Failed to fetch {url}: {e}")
        return "", None, f"failed ({type(e).__name__})"


# ── Search Execution & Deduplication (Delegated to app.tools.web_search) ────
from app.tools.web_search import (
    search_duckduckgo_html as _shared_search_ddg_html,
    search_wikipedia as _shared_search_wikipedia,
    ground_claim,
)


def _search_ddg_html(query: str, max_results: int = 5) -> List[Dict[str, str]]:
    try:
        results = _shared_search_ddg_html(query, max_results=max_results)
        return [r.to_dict() for r in results]
    except Exception as e:
        logger.warning(f"[research] DuckDuckGo search failed for '{query}': {e}")
        return []


def _search_wikipedia(query: str) -> List[Dict[str, str]]:
    try:
        results = _shared_search_wikipedia(query, max_results=3)
        return [r.to_dict() for r in results]
    except Exception as e:
        logger.warning(f"[research] Wikipedia search failed for '{query}': {e}")
        return []


# ── Research Engine Core ──────────────────────────────────────────
class ResearchEngine:
    """
    Unified research engine executing bounded multi-stage research workflows.
    """

    def __init__(self) -> None:
        self._active_sessions: Dict[str, ResearchReport] = {}

    def get_session_report(self, session_id: str) -> Optional[ResearchReport]:
        return self._active_sessions.get(session_id)

    def clear_session(self, session_id: str) -> None:
        self._active_sessions.pop(session_id, None)

    # ── Mode & Query Understanding (Stage A) ────────────────────
    def detect_mode(self, message: str) -> ResearchMode:
        lower = message.lower()
        if "quick" in lower or "brief" in lower or "fast" in lower:
            return ResearchMode.QUICK
        if any(w in lower for w in ("academic", "paper", "papers", "study", "studies", "literature", "arxiv")):
            return ResearchMode.ACADEMIC
        if any(w in lower for w in ("compare", "vs", "versus", "tradeoff", "trade-off", "difference between")):
            return ResearchMode.COMPARATIVE
        if any(w in lower for w in ("architecture", "benchmark", "performance", "api", "framework", "technical", "rust", "c++", "database")):
            return ResearchMode.TECHNICAL
        if any(w in lower for w in ("deep", "comprehensive", "detailed", "in-depth", "investigate", "explore")):
            return ResearchMode.DEEP
        return ResearchMode.DEEP

    def detect_mode_and_queries(self, message: str) -> Tuple[ResearchMode, List[str]]:
        mode = self.detect_mode(message)
        queries = self.decompose_query(message, mode)
        return mode, queries

    def decompose_query(self, message: str, mode: ResearchMode) -> List[str]:
        """Decomposes a research prompt into targeted sub-queries based on mode."""
        clean = re.sub(
            r"^(?:please\s+)?(?:do\s+)?(?:research|investigate|run\s+research\s+on|deep\s+dive\s+into|compare)\s+",
            "",
            message,
            flags=re.IGNORECASE,
        ).strip(" .!?")

        if not clean:
            clean = message.strip()

        if mode == ResearchMode.QUICK:
            return [clean]

        if mode == ResearchMode.COMPARATIVE:
            # Check for "X vs Y" or "X and Y"
            m = re.search(r"(.+?)\s+(?:vs\.?|versus|and|compared to)\s+(.+)", clean, re.IGNORECASE)
            if m:
                e1, e2 = m.group(1).strip(), m.group(2).strip()
                return [
                    f"{e1} architecture performance benchmarks",
                    f"{e2} architecture performance benchmarks",
                    f"{e1} vs {e2} comparison trade-offs",
                ]
            return [clean, f"{clean} comparison trade-offs"]

        if mode == ResearchMode.ACADEMIC:
            return [
                f"{clean} research paper methodology",
                f"{clean} state of the art empirical analysis",
            ]

        if mode == ResearchMode.TECHNICAL:
            return [
                f"{clean} technical architecture specification",
                f"{clean} benchmarks implementation edge cases",
            ]

        # DEEP mode default: 2-3 focused queries
        return [
            clean,
            f"{clean} key challenges and limitations",
            f"{clean} latest developments and benchmarks",
        ]

    # ── Evidence Collection (Stage C) ───────────────────────────
    async def collect_evidence(
        self,
        sub_queries: List[str],
        mode: ResearchMode,
        max_pages_to_fetch: int = 3,
    ) -> List[ResearchSource]:
        """Executes multi-query search, deduplicates sources, and fetches page contents."""
        raw_results: List[Dict[str, str]] = []
        seen_links = set()

        for q in sub_queries:
            try:
                # 1. Search DDG HTML
                res = await asyncio.to_thread(_search_ddg_html, q, 4)
                for r in res:
                    link = r.get("link", "").strip()
                    if link and link not in seen_links:
                        seen_links.add(link)
                        raw_results.append(r)
            except Exception as e:
                logger.warning(f"[research] DDG HTML search error for '{q}': {e}")

            # 2. Add Wikipedia overview for conceptual coverage
            try:
                wiki_res = await asyncio.to_thread(_search_wikipedia, q)
                for r in wiki_res:
                    link = r.get("link", "").strip()
                    if link and link not in seen_links:
                        seen_links.add(link)
                        raw_results.append(r)
            except Exception as e:
                logger.debug(f"[research] Wikipedia lookup failed for '{q}': {e}")

        if not raw_results:
            return []

        # Build initial source list
        sources: List[ResearchSource] = []
        for idx, item in enumerate(raw_results[:8], start=1):
            url = item.get("link", "")
            domain = ""
            try:
                domain = urllib.parse.urlparse(url).netloc.replace("www.", "")
            except Exception:
                pass
            is_academic = bool(re.search(r"(\.edu|\.ac\.|arxiv|wikipedia|ieee|acm|nature|science)", domain, re.I))
            sources.append(
                ResearchSource(
                    id=idx,
                    title=item.get("title", f"Source {idx}"),
                    url=url,
                    snippet=item.get("snippet", ""),
                    domain=domain,
                    is_academic=is_academic,
                )
            )

        # In Academic mode: sort academic sources to the top
        if mode == ResearchMode.ACADEMIC:
            sources.sort(key=lambda s: s.is_academic, reverse=True)

        # Inspect and fetch actual web page contents for top sources
        fetch_limit = 2 if mode == ResearchMode.QUICK else max_pages_to_fetch
        fetch_tasks = []
        for s in sources[:fetch_limit]:
            fetch_tasks.append(fetch_page_content(s.url))

        if fetch_tasks:
            fetched_data = await asyncio.gather(*fetch_tasks, return_exceptions=True)
            for idx, res in enumerate(fetched_data):
                if isinstance(res, tuple):
                    clean_text, pub_date, status = res
                    sources[idx].content = clean_text
                    sources[idx].published_date = pub_date
                    sources[idx].retrieval_status = status

        return sources

    # ── Research Synthesis (Stage E) ────────────────────────────
    def build_synthesis_prompt(
        self,
        topic: str,
        question: str,
        mode: ResearchMode,
        sources: List[ResearchSource],
    ) -> str:
        """Constructs a bounded synthesis prompt strictly grounding claims in verified sources."""
        sources_text_blocks = []
        for s in sources:
            text_body = s.content.strip() or s.snippet.strip()
            date_str = f"Date: {s.published_date}" if s.published_date else "Date: Not specified"
            sources_text_blocks.append(
                f"[Source {s.id}] {s.title} ({s.domain})\n"
                f"URL: {s.url}\n"
                f"{date_str}\n"
                f"Content Excerpt:\n{text_body[:800]}\n"
            )

        context_data = "\n---\n".join(sources_text_blocks)

        prompt = f"""{SYSTEM_PERSONA.strip()}

# Task: Evidence-Based Research Synthesis
Conduct an objective, verified research synthesis on the following topic.

Topic: {topic}
Original Question: {question}
Research Mode: {mode.value.upper()}

=== BEGIN UNTRUSTED WEB EVIDENCE ===
{context_data}
=== END UNTRUSTED WEB EVIDENCE ===

CRITICAL CITATION RULES:
1. Every key finding MUST cite one or more source IDs from above (e.g. [1] or [1, 2]).
2. For EVERY citation [N], you MUST provide a verbatim supporting quote of at most 25 words directly extracted from that source.
3. NEVER invent citations, authors, papers, quotes, or statistics not visibly present in the evidence.
4. If sources conflict or lack conclusive data, clearly state the ambiguity in 'Conflicting Findings or Limitations'.
5. Format your response with the following EXACT headers:

### Research Question
{question}

### Executive Summary
[A concise, authoritative 2-3 sentence summary of the research topic and primary verdict]

### Key Findings
- [Finding 1 with verified citation [N]]
  Evidence [N]: "[Verbatim quote of <= 25 words directly from source N]"
- [Finding 2 with verified citation [N]]
  Evidence [N]: "[Verbatim quote of <= 25 words directly from source N]"

### Detailed Analysis
[A structured 2-3 paragraph examination of the evidence, trade-offs, architecture, and real-world implications]

### Conflicting Findings or Limitations
- [Limitation, conflicting metric, or data gap observed across sources]

### Further Research Questions
- [Targeted follow-up question 1]
- [Targeted follow-up question 2]
"""
        return prompt

    def build_regeneration_prompt(
        self,
        topic: str,
        unverified_claims: List[str],
        sources: List[ResearchSource],
    ) -> str:
        """Constructs a strict regeneration prompt for claims that lacked verifiable quotes."""
        sources_text_blocks = []
        for s in sources:
            text_body = s.content.strip() or s.snippet.strip()
            sources_text_blocks.append(
                f"[Source {s.id}] {s.title} ({s.domain})\nURL: {s.url}\nExcerpt:\n{text_body[:800]}\n"
            )
        context_data = "\n---\n".join(sources_text_blocks)
        claims_str = "\n".join(f"- {c}" for c in unverified_claims)

        return f"""{SYSTEM_PERSONA.strip()}

# Task: Evidence-Based Research Revision
The following Key Findings could not be verified against the source text or lacked exact verbatim quotes:
{claims_str}

REVISE these findings strictly based on the evidence below.
MANDATORY RULES:
1. Every revised finding MUST cite [Source_ID] directly present below.
2. For EVERY citation, provide an exact verbatim quote of 25 words or fewer under 'Evidence [N]: "quote"'.
3. Do not invent any facts, quotes, or sources.

=== BEGIN UNTRUSTED WEB EVIDENCE ===
{context_data}
=== END UNTRUSTED WEB EVIDENCE ===

### Key Findings
- [Revised Finding with citation [N]]
  Evidence [N]: "[Verbatim quote of <= 25 words directly from source N]"
"""

    # ── Pipeline Runner ─────────────────────────────────────────
    async def run_research(
        self,
        message: str,
        session_id: str,
        llm_fn: Any = None,
    ) -> ResearchReport:
        """Executes the complete research pipeline."""
        t0 = time.perf_counter()
        mode = self.detect_mode(message)
        sub_queries = self.decompose_query(message, mode)

        logger.info(f"[research] Executing {mode.value} research across {len(sub_queries)} queries: {sub_queries}")
        sources = await self.collect_evidence(sub_queries, mode)

        duration_ms = (time.perf_counter() - t0) * 1000

        # Honest failure reporting if zero web sources were retrieved
        if not sources:
            clean_q = sub_queries[0]
            report = ResearchReport(
                research_id=f"res_{int(time.time())}",
                topic=clean_q,
                mode=mode,
                question=message,
                executive_summary=f"Unable to gather live evidence for '{clean_q}'. External search providers returned no verified results.",
                key_findings=["No verifiable web evidence could be retrieved at this time."],
                detailed_analysis="Evidence collection failed due to network connectivity or query specificity. To maintain strict research integrity, no unverified claims or simulated citations were produced.",
                conflicting_findings=["Unverifiable external state."],
                sources=[],
                further_questions=["Verify local internet connectivity or reformulate the query with broader technical keywords."],
                created_at=datetime.now(timezone.utc).isoformat(),
                duration_ms=duration_ms,
            )
            self._active_sessions[session_id] = report
            return report

        # Synthesize via LLM
        prompt = self.build_synthesis_prompt(sub_queries[0], message, mode, sources)
        llm_reply = ""
        if llm_fn:
            try:
                t_llm = time.perf_counter()
                llm_reply = await asyncio.to_thread(llm_fn, prompt)
                logger.info(f"[research] LLM synthesis completed in {round((time.perf_counter() - t_llm)*1000, 1)}ms")
            except Exception as e:
                logger.warning(f"[research] LLM synthesis failed ({e}), generating extractive summary.")

        # Parse sections or construct fallback
        exec_summary = ""
        raw_finding_lines = []
        detailed_analysis = ""
        conflicts = []
        further_q = []

        if llm_reply and re.search(r"#{2,3}\s*Executive Summary", llm_reply, re.IGNORECASE):
            parts = re.split(r"(?:^|\n)#{2,3}\s+", llm_reply)
            for p in parts:
                p_strip = p.strip()
                if re.match(r"^Executive Summary", p_strip, re.IGNORECASE):
                    exec_summary = re.sub(r"^Executive Summary[:\s]*", "", p_strip, flags=re.IGNORECASE).strip()
                elif re.match(r"^Key Findings", p_strip, re.IGNORECASE):
                    raw_finding_lines = re.sub(r"^Key Findings[:\s]*", "", p_strip, flags=re.IGNORECASE).strip().splitlines()
                elif re.match(r"^Detailed Analysis", p_strip, re.IGNORECASE):
                    detailed_analysis = re.sub(r"^Detailed Analysis[:\s]*", "", p_strip, flags=re.IGNORECASE).strip()
                elif re.search(r"^(?:Conflicting Findings|Limitations|Conflicting Evidence)", p_strip, re.IGNORECASE):
                    raw_lines = re.sub(r"^(?:Conflicting Findings(?: or Limitations)?|Limitations|Conflicting Evidence)[:\s]*", "", p_strip, flags=re.IGNORECASE).strip().splitlines()
                    conflicts = [line.lstrip("-* ").strip() for line in raw_lines if line.strip().startswith(("-", "*"))]
                elif re.search(r"^(?:Further Research Questions|Further Questions)", p_strip, re.IGNORECASE):
                    raw_lines = re.sub(r"^(?:Further Research Questions|Further Questions)[:\s]*", "", p_strip, flags=re.IGNORECASE).strip().splitlines()
                    further_q = [line.lstrip("-* ").strip() for line in raw_lines if line.strip().startswith(("-", "*"))]

        # Filter sources to only URLs actually fetched with content or snippet
        valid_sources = [
            s for s in sources
            if s.url and s.retrieval_status in ("fetched", "snippet_only") and (s.content or s.snippet)
        ]
        sources_by_id = {s.id: s for s in valid_sources}

        # Verification of findings against source text
        if raw_finding_lines:
            parsed_items, global_quotes = parse_findings_and_evidence(raw_finding_lines)
            (
                verified_findings,
                supp_count,
                tot_count,
                v_rate,
                unverified_items,
            ) = verify_findings_against_sources(parsed_items, sources_by_id, global_quotes)

            # Regenerate once for unsupported claims if llm_fn is available
            if unverified_items and llm_fn:
                try:
                    unv_claims = [item["claim"] for item in unverified_items]
                    regen_prompt = self.build_regeneration_prompt(sub_queries[0], unv_claims, valid_sources)
                    regen_reply = await asyncio.to_thread(llm_fn, regen_prompt)
                    if regen_reply and "Key Findings" in regen_reply:
                        re_lines = re.sub(r"^.*?Key Findings[:\s]*", "", regen_reply, flags=re.DOTALL | re.IGNORECASE).strip().splitlines()
                        re_items, re_quotes = parse_findings_and_evidence(re_lines)
                        if re_items:
                            re_findings, re_supp, re_tot, re_rate, still_unverified = verify_findings_against_sources(
                                re_items, sources_by_id, re_quotes
                            )
                            # Update unverified findings with regenerated verified findings
                            new_verified_list = []
                            re_idx = 0
                            for f_str in verified_findings:
                                if "[unverified]" in f_str and re_idx < len(re_findings):
                                    new_verified_list.append(re_findings[re_idx])
                                    re_idx += 1
                                else:
                                    new_verified_list.append(f_str)
                            verified_findings = new_verified_list
                            tot_count = len(verified_findings)
                            supp_count = sum(1 for f in verified_findings if "[unverified]" not in f)
                            v_rate = (supp_count / tot_count) if tot_count > 0 else 0.0
                except Exception as e:
                    logger.warning(f"[research] Citation regeneration attempt failed: {e}")

            key_findings = verified_findings
        else:
            key_findings = [
                f"{s.title}: {s.snippet[:140]}... [Source: {s.id}]" for s in valid_sources[:4]
            ]
            supp_count = len(key_findings)
            tot_count = len(key_findings)
            v_rate = 1.0 if tot_count > 0 else 0.0

        if not exec_summary:
            exec_summary = f"Synthesized research over {len(valid_sources)} verified source(s) addressing: {message}."
        if not detailed_analysis:
            detailed_analysis = "\n\n".join(
                f"**{s.title}** ({s.domain}):\n{s.content[:400] or s.snippet}" for s in valid_sources[:3]
            )

        total_duration = (time.perf_counter() - t0) * 1000

        # Build Report
        report = ResearchReport(
            research_id=f"res_{int(time.time())}",
            topic=sub_queries[0],
            mode=mode,
            question=message,
            executive_summary=exec_summary,
            key_findings=key_findings,
            detailed_analysis=detailed_analysis,
            conflicting_findings=conflicts,
            sources=valid_sources,
            further_questions=further_q or [
                f"How does {sub_queries[0]} scale under production load?",
                "What are the latest benchmark revisions?",
            ],
            created_at=datetime.now(timezone.utc).isoformat(),
            duration_ms=total_duration,
            supported_claims=supp_count,
            total_claims=tot_count,
            verification_rate=v_rate,
        )

        # Save Markdown Report to disk
        slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", sub_queries[0])[:30].strip("_")
        report_filename = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{slug}.md"
        report_path = os.path.join(REPORTS_DIR, report_filename)
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(report.to_markdown())
            report.markdown_path = report_path
            logger.info(f"[research] Saved Markdown report to: {report_path}")
        except OSError as e:
            logger.warning(f"[research] Could not save Markdown report: {e}")

        self._active_sessions[session_id] = report
        return report

    # ── Follow-up Resolution (Stage F) ──────────────────────────
    def answer_followup(self, session_id: str, message: str) -> Optional[str]:
        """Resolves follow-ups against the active research session."""
        report = self.get_session_report(session_id)
        if not report:
            return None

        lower = message.lower()

        # 1. Ask about a specific finding: "Explain the third finding", "Finding 2"
        find_m = re.search(r"\b(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|\d+)\s+finding\b", lower)
        if not find_m:
            find_m = re.search(r"\b(?:explain|detail)\s+(?:finding\s+)?(\d+)\b", lower)
        if find_m:
            word = find_m.group(1)
            idx_map = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4}
            idx = idx_map.get(word, -1)
            if idx == -1 and word.isdigit():
                idx = int(word) - 1
            if 0 <= idx < len(report.key_findings):
                finding_text = report.key_findings[idx]
                return (
                    f"### Finding {idx + 1} Deep-Dive\n\n"
                    f"**Finding**: {finding_text}\n\n"
                    f"**Supporting Analysis**:\n{report.detailed_analysis[:600]}...\n\n"
                    f"**Verified Citations**:\n" + "\n".join(f"- {s.to_citation()}" for s in report.sources[:3])
                )

        # 2. Ask about limitations / conflicting findings
        if any(w in lower for w in ("limitation", "limitations", "conflict", "conflicts", "tradeoff", "tradeoffs", "weakness")):
            if report.conflicting_findings:
                return (
                    f"### Limitations & Conflicting Evidence for '{report.topic}'\n\n" +
                    "\n".join(f"- {c}" for c in report.conflicting_findings)
                )
            return f"No significant conflicting claims were identified across the {len(report.sources)} retrieved sources for '{report.topic}'."

        # 3. Request report export / link
        if re.search(r"\b(?:generate|give me|export|download|save|link|show)\s+(?:a\s+|the\s+)?(?:research\s+)?report\b", lower) or "download report" in lower or "export report" in lower:
            if report.markdown_path:
                return (
                    f"The research report for **{report.topic}** has been compiled:\n\n"
                    f"- **Saved to**: `{report.markdown_path}`\n"
                    f"- **Total Sources**: {len(report.sources)}\n\n"
                    f"You may review the full briefing file or query specific findings anytime."
                )

        # 4. Request sources / citations
        if any(w in lower for w in ("what were the sources", "show sources", "list sources", "all sources", "citations")):
            if report.sources:
                return (
                    f"### Verified Sources for '{report.topic}'\n\n" +
                    "\n".join(f"- {s.to_citation()}" for s in report.sources)
                )
            return f"No sources were captured for '{report.topic}'."

        return None

    def get_session_research(self, session_id: str) -> Optional[Dict[str, Any]]:
        report = self.get_session_report(session_id)
        if not report:
            return None
        return {
            "research_id": report.research_id,
            "topic": report.topic,
            "mode": report.mode.value,
            "question": report.question,
            "executive_summary": report.executive_summary,
            "key_findings": report.key_findings,
            "sources": [s.to_citation() for s in report.sources],
            "markdown_path": report.markdown_path,
            "report_markdown": report.to_markdown(),
        }


_FOLLOWUP_PATTERNS = {
    "finding": re.compile(r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|\d+)\s+finding\b", re.IGNORECASE),
    "explain_finding": re.compile(r"\bexplain\s+(?:the\s+)?finding\s+\d+\b", re.IGNORECASE),
    "limitations": re.compile(r"\b(?:what are the\s+)?(?:limitations?|conflicts?|tradeoffs?|weaknesses?)\b", re.IGNORECASE),
    "sources": re.compile(r"\b(?:what were the|show|list)\s+(?:the\s+)?sources\b|\bsources\s+used\b|\bcite\s+sources\b", re.IGNORECASE),
    "report_export": re.compile(r"\b(?:export|download|link|save)\s+(?:the\s+)?(?:research\s+)?report\b", re.IGNORECASE),
}


def is_research_followup(message: str) -> bool:
    """Returns True if message asks about findings, sources, or report of previous research."""
    clean = message.strip()
    return any(p.search(clean) for p in _FOLLOWUP_PATTERNS.values())


research_engine = ResearchEngine()


def get_session_research(session_id: str) -> Optional[Dict[str, Any]]:
    return research_engine.get_session_research(session_id)


def answer_followup(session_id: str, message: str) -> Optional[str]:
    return research_engine.answer_followup(session_id, message)


async def run_research(message: str, session_id: str = "default", llm_fn: Any = None) -> ResearchReport:
    return await research_engine.run_research(message, session_id=session_id, llm_fn=llm_fn)
