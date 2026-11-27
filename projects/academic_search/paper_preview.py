"""Quick paper previews: abstract key points for deciding whether to read a paper.

Everything here is derived from the abstract text. Key points are sentences quoted
verbatim from the abstract and grouped either by the abstract's own section headings
or by keyword rules. Nothing is paraphrased or generated, and the method is recorded
with every preview so the UI can label it as derived output.
"""

import re
import threading
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

from .config import Config
from .providers import OpenAlexSearcher

PREVIEW_METHOD = "derived:abstract-sentence-rules-v1"

SECTIONS = {
    "background": "Background",
    "aim": "Aim",
    "method": "Method",
    "data": "Data & sample",
    "results": "Findings",
    "conclusion": "Conclusion & implications",
    "limitations": "Limitations",
}

# Section headings used by structured abstracts (PubMed, Emerald, Elsevier and others).
_HEADINGS = [
    (r"background|introduction|context|rationale|motivation", "background"),
    (r"objectives?|aims?|purpose|goals?|research questions?", "aim"),
    (r"design/methodology/approach|methods?|methodology|materials and methods|approach|design"
     r"|study design|experimental design", "method"),
    (r"data|participants|setting|samples?|patients|subjects|population|data sources?", "data"),
    (r"results?|findings|main outcomes?(?: and measures)?|outcomes?", "results"),
    (r"research limitations/implications|limitations?", "limitations"),
    (r"conclusions?|implications|practical implications|social implications|discussion"
     r"|originality/value|significance|interpretation", "conclusion"),
]
_HEADING_PATTERN = re.compile(
    r"\b(?P<label>" + "|".join(pattern for pattern, _ in _HEADINGS) + r")\s*[:：]\s*",
    re.IGNORECASE,
)

# Keyword cues for unstructured abstracts. Weights favor explicit statements.
_CUES = {
    "aim": [
        (3, r"\b(?:this|the present|our) (?:study|paper|article|research|work|review) (?:aims?|seeks?|sets out|investigates?|examines?|explores?|analy[sz]es|assesses|evaluates|proposes?|develops?|addresses|focuses)"),
        (3, r"\b(?:the )?(?:aim|purpose|objective|goal)s? of (?:this|the present|our)"),
        (3, r"\bwe (?:aim|seek|set out|investigate|examine|explore|analy[sz]e|assess|evaluate|propose|develop|study|ask)\b"),
        (2, r"\bin this (?:study|paper|article|work|review)\b"),
        (1, r"\bresearch questions?\b|\bhypothes[ie]s\b"),
    ],
    "method": [
        (3, r"\b(?:we|this study|the study|the authors) (?:use[sd]?|employ(?:s|ed)?|appl(?:y|ies|ied)|adopt(?:s|ed)?|estimate[sd]?|conduct(?:s|ed)?|perform(?:s|ed)?|buil[dt]s?|construct(?:s|ed)?|combine[sd]?)\b"),
        (2, r"\busing (?:a|an|the)?\s*\w+"),
        (2, r"\b(?:regression|econometric|panel data|difference-in-differences|instrumental variables?|ardl|var model|structural equation|sem\b|machine learning|deep learning|neural network|random forest|simulation|agent-based|life[- ]cycle assessment|meta-analysis|systematic review|case stud(?:y|ies)|survey|questionnaire|interviews?|focus groups?|thematic analysis|experiment(?:s|al)?|randomi[sz]ed|model(?:l)?ing framework|framework)\b"),
        (1, r"\bbased on\b|\bmethod(?:s|ology)?\b|\bapproach\b"),
    ],
    "data": [
        (3, r"\b\d[\d,.]*\s+(?:participants|respondents|patients|firms|companies|countries|households|students|articles|papers|studies|observations|cities|provinces|regions|hospitals|banks|users|interviews|individuals|subjects|cases|samples|plants|sites|farms|schools|employees|tweets|documents)\b"),
        (2, r"\b(?:data|dataset|sample|panel)\b.*\b(?:from|of|covering|collected)\b"),
        (2, r"\b(?:between|from) (?:19|20)\d\d (?:to|and|until) (?:19|20)\d\d\b|\b(?:19|20)\d\d\s*[–-]\s*(?:19|20)\d\d\b"),
    ],
    "results": [
        (3, r"\b(?:results?|findings|analys[ie]s|estimates|evidence) (?:show|shows|showed|indicate[sd]?|suggest(?:s|ed)?|reveal(?:s|ed)?|demonstrate[sd]?|confirm(?:s|ed)?|highlight(?:s|ed)?|point to)\b"),
        (3, r"\bwe (?:find|found|show|showed|observe[d]?|identify|identified|document(?:ed)?)\b"),
        (2, r"\b(?:found|shown|observed) (?:that|to)\b|\bsignificant(?:ly)?\b|\bp\s*[<=]\s*0?\.\d+"),
        (1, r"\b(?:increase[sd]?|decrease[sd]?|reduce[sd]?|improve[sd]?|outperform(?:s|ed)?|higher|lower)\b|\d+(?:\.\d+)?\s?%"),
    ],
    "conclusion": [
        (3, r"\b(?:we conclude|in conclusion|to conclude|overall,|taken together)\b"),
        (3, r"\b(?:these|our|the) (?:findings|results) (?:have|provide|offer|inform|suggest|imply|underscore|highlight)\b"),
        (2, r"\bimplications?\b|\bpolicy ?makers?\b|\bpolicy\b.*\bshould\b|\brecommend(?:s|ed|ations?)?\b|\bcontribut(?:e|es|ion)s? to\b"),
        (1, r"\bfuture research\b|\bshould\b"),
    ],
    "limitations": [
        (3, r"\blimitations?\b|\bcaveats?\b"),
        (2, r"\b(?:is|are|was|were) limited (?:to|by)\b|\bfuture (?:work|research|studies) (?:should|could|is needed)\b"),
    ],
}
_COMPILED_CUES = {key: [(weight, re.compile(pattern, re.IGNORECASE)) for weight, pattern in cues]
                  for key, cues in _CUES.items()}

_DESIGNS = [
    ("Systematic review", r"\bsystematic (?:literature )?review\b|\bprisma\b|\bscoping review\b"),
    ("Meta-analysis", r"\bmeta-?analys[ie]s\b"),
    ("Literature review", r"\b(?:literature|narrative|critical) review\b|\bthis review\b|\bwe review\b"),
    ("Randomized trial", r"\brandomi[sz]ed (?:controlled )?trials?\b|\brct\b"),
    ("Survey / questionnaire", r"\bsurvey(?:s|ed)?\b|\bquestionnaires?\b"),
    ("Interviews / qualitative", r"\binterviews?\b|\bfocus groups?\b|\bqualitative\b|\bthematic analysis\b"),
    ("Case study", r"\bcase stud(?:y|ies)\b"),
    ("Experiment", r"\bexperiments?\b|\bexperimental\b|\blaboratory\b"),
    ("Simulation / modelling", r"\bsimulations?\b|\bagent-based\b|\bintegrated assessment models?\b|\bgeneral equilibrium\b|\bcge\b"),
    ("Machine learning", r"\bmachine learning\b|\bdeep learning\b|\bneural networks?\b|\brandom forests?\b|\btransformers?\b|\blarge language models?\b|\bllms?\b"),
    ("Econometric analysis", r"\bpanel data\b|\bregressions?\b|\beconometric\b|\bdifference-in-differences\b|\binstrumental variables?\b|\bardl\b|\bcointegration\b"),
    ("Bibliometric analysis", r"\bbibliometric\b|\bscientometric\b|\bco-citation\b"),
    ("Observational study", r"\bcohort\b|\bcross-sectional\b|\bobservational\b|\bretrospective\b|\bprospective\b"),
    ("Life-cycle assessment", r"\blife[- ]cycle assessments?\b|\blca\b"),
]
_COMPILED_DESIGNS = [(label, re.compile(pattern, re.IGNORECASE)) for label, pattern in _DESIGNS]

_SCALE_PATTERNS = [
    re.compile(r"\b\d[\d,.]*\s+(?:participants|respondents|patients|firms|companies|countries|households|students"
               r"|articles|papers|studies|publications|observations|cities|provinces|regions|hospitals|banks|users"
               r"|interviews|individuals|subjects|cases|samples|plants|sites|farms|schools|employees|tweets"
               r"|documents|experts|stakeholders)\b", re.IGNORECASE),
    re.compile(r"\b(?:between|from) (?:19|20)\d\d (?:to|and|until) (?:19|20)\d\d\b", re.IGNORECASE),
    re.compile(r"\b(?:19|20)\d\d\s*[–-]\s*(?:19|20)\d\d\b"),
]

_ABBREVIATIONS = re.compile(
    r"\b(?:e\.g|i\.e|et al|vs|cf|fig|figs|eq|eqs|approx|ca|no|nos|vol|pp|resp|incl|esp|dr|prof|st|mr|ms)\.$",
    re.IGNORECASE,
)

_STOPWORDS = frozenset("""
a an and are as at be by for from in into is it its of on or that the their this to with without
study studies paper papers research analysis review approach using use based new towards toward via
""".split())

MAX_POINTS_PER_SECTION = 2

# Publisher boilerplate that says nothing about the study itself.
_BOILERPLATE = re.compile(
    r"^(?:data availability|code availability|conflicts? of interest|funding|supplementary|graphical abstract"
    r"|highlights|keywords?|jel(?: classification| codes?)?)\b|©|\ball rights reserved\b|\bpublished by\b"
    r"|\bthis article is protected by copyright\b|\blicensee\b",
    re.IGNORECASE,
)


def split_sentences(text: str) -> List[str]:
    """Split an abstract into sentences without breaking on common abbreviations."""
    text = " ".join((text or "").split())
    if not text:
        return []
    pieces = re.split(r"(?<=[.!?])\s+(?=[\"“(\[]?[A-Z0-9])", text)
    sentences: List[str] = []
    for piece in pieces:
        if sentences and _ABBREVIATIONS.search(sentences[-1]):
            sentences[-1] = f"{sentences[-1]} {piece}"
        else:
            sentences.append(piece)
    return [sentence.strip() for sentence in sentences if sentence.strip()]


def _structured_sections(abstract: str) -> List[Tuple[str, str]]:
    """Return (section key, text) pairs when the abstract uses section headings."""
    # A heading starts the abstract or a sentence, or is written in capitals ("METHODS:").
    matches = [
        match for match in _HEADING_PATTERN.finditer(abstract)
        if match.start() == 0 or abstract[:match.start()].rstrip()[-1:] in ".!?"
        or match.group("label").isupper()
    ]
    if len(matches) < 2:
        return []
    sections = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(abstract)
        body = abstract[match.end():end].strip()
        label = match.group("label").lower()
        key = next(section for pattern, section in _HEADINGS if re.fullmatch(pattern, label, re.IGNORECASE))
        if body:
            sections.append((key, body))
    return sections


def _score(sentence: str) -> Dict[str, int]:
    return {key: sum(weight for weight, cue in cues if cue.search(sentence))
            for key, cues in _COMPILED_CUES.items()}


def key_points(abstract: str) -> Dict[str, Any]:
    """Group verbatim abstract sentences into reading sections."""
    structured = _structured_sections(abstract)
    grouped: Dict[str, List[str]] = {}
    if structured:
        for key, body in structured:
            content = [sentence for sentence in split_sentences(body) if not _BOILERPLATE.search(sentence)]
            grouped.setdefault(key, []).extend(content[:MAX_POINTS_PER_SECTION])
    else:
        ranked: Dict[str, List[Tuple[int, int, str]]] = {}
        sentences = split_sentences(abstract)
        for position, sentence in enumerate(sentences):
            if _BOILERPLATE.search(sentence):
                continue
            scores = _score(sentence)
            key, best = max(scores.items(), key=lambda item: item[1])
            if best >= 2:
                ranked.setdefault(key, []).append((best, position, sentence))
            elif position == 0 and len(sentences) > 2:
                ranked.setdefault("background", []).append((1, position, sentence))
        for key, candidates in ranked.items():
            chosen = sorted(candidates, key=lambda item: (-item[0], item[1]))[:MAX_POINTS_PER_SECTION]
            grouped[key] = [sentence for _, _, sentence in sorted(chosen, key=lambda item: item[1])]
    points = [
        {"key": key, "label": SECTIONS[key], "sentences": grouped[key][:MAX_POINTS_PER_SECTION]}
        for key in SECTIONS if grouped.get(key)
    ]
    return {"points": points, "structured": bool(structured)}


def study_designs(text: str) -> List[str]:
    designs = [label for label, pattern in _COMPILED_DESIGNS if pattern.search(text)]
    if "Systematic review" in designs and "Literature review" in designs:
        designs.remove("Literature review")
    return designs


def scale_facts(abstract: str) -> List[str]:
    facts: List[str] = []
    for pattern in _SCALE_PATTERNS:
        for match in pattern.finditer(abstract):
            value = match.group(0).strip()
            if value.lower() not in (fact.lower() for fact in facts):
                facts.append(value)
    return facts[:6]


def query_terms(query: str) -> List[str]:
    """Return the meaningful words of a search query, without duplicates."""
    words = re.findall(r"[\w-]+", (query or "").lower())
    return list(dict.fromkeys(word for word in words if len(word) > 2 and word not in _STOPWORDS))[:12]


def _term_present(term: str, text: str) -> bool:
    # Match the word and simple inflections (model → models, modelling).
    return re.search(rf"\b{re.escape(term[:-1] if len(term) > 5 and term.endswith('s') else term)}\w*",
                     text, re.IGNORECASE) is not None


class AbstractLookup:
    """Find a missing abstract by exact DOI only, so another paper's abstract is never shown."""

    CROSSREF_URL = "https://api.crossref.org/works/"
    SEMANTIC_SCHOLAR_URL = "https://api.semanticscholar.org/graph/v1/paper/DOI:"
    TIMEOUT = 6
    CACHE_SIZE = 512

    def __init__(self, config: Optional[Config] = None):
        self.config = config or Config()
        self.openalex = OpenAlexSearcher(self.config)
        self._cache: "OrderedDict[str, Tuple[Optional[str], Optional[str], List[Dict[str, str]]]]" = OrderedDict()
        self._lock = threading.Lock()

    def _from_openalex(self, doi: str) -> Optional[str]:
        work = self.openalex._make_request(f"{self.openalex.BASE_URL}/works/doi:{doi}", {"mailto": self.openalex.email})
        if isinstance(work, dict):
            return self.openalex._reconstruct_abstract(work.get("abstract_inverted_index")) or None
        return None

    def _from_crossref(self, doi: str) -> Optional[str]:
        response = requests.get(self.CROSSREF_URL + quote(doi, safe="/"), timeout=self.TIMEOUT,
                                headers={"User-Agent": f"AcademicSearch/1.0 (mailto:{self.config.contact_email})"})
        if response.status_code != 200:
            return None
        abstract = (response.json().get("message") or {}).get("abstract") or ""
        return re.sub(r"<[^>]+>", " ", abstract).strip() or None

    def _from_semantic_scholar(self, doi: str) -> Optional[str]:
        key = self.config.api.semantic_scholar_api_key
        response = requests.get(self.SEMANTIC_SCHOLAR_URL + quote(doi, safe="/"), params={"fields": "abstract"},
                                headers={"x-api-key": key} if key else {}, timeout=self.TIMEOUT)
        if response.status_code != 200:
            return None
        return (response.json().get("abstract") or "").strip() or None

    def find(self, doi: str) -> Tuple[Optional[str], Optional[str], List[Dict[str, str]]]:
        """Return (abstract, source, attempts) for a DOI."""
        key = doi.strip().lower()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        attempts: List[Dict[str, str]] = []
        found: Tuple[Optional[str], Optional[str]] = (None, None)
        sources: List[Tuple[str, Callable[[str], Optional[str]]]] = [
            ("OpenAlex", self._from_openalex), ("Crossref", self._from_crossref),
            ("Semantic Scholar", self._from_semantic_scholar),
        ]
        for name, fetch in sources:
            try:
                abstract = fetch(key)
            except (requests.RequestException, ValueError):
                attempts.append({"source": name, "status": "failed"})
                continue
            if abstract:
                attempts.append({"source": name, "status": "found"})
                found = (" ".join(abstract.split()), name)
                break
            attempts.append({"source": name, "status": "not_found"})
        result = (*found, attempts)
        # Only cache answers; a failed source may work on the next preview.
        if found[0] or all(attempt["status"] == "not_found" for attempt in attempts):
            with self._lock:
                self._cache[key] = result
                while len(self._cache) > self.CACHE_SIZE:
                    self._cache.popitem(last=False)
        return result


def build_preview(title: str, abstract: Optional[str], doi: Optional[str], query: str,
                  lookup: Optional[AbstractLookup]) -> Dict[str, Any]:
    abstract = " ".join((abstract or "").split()) or None
    abstract_source = "search result" if abstract else None
    lookup_info: Dict[str, Any] = {"attempted": False, "attempts": []}
    normalized_doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (doi or "").strip(), flags=re.IGNORECASE)
    if not abstract and lookup is not None and re.match(r"^10\.\d{4,9}/\S+$", normalized_doi):
        found, source, attempts = lookup.find(normalized_doi)
        lookup_info = {"attempted": True, "attempts": attempts, "by": "doi"}
        if found:
            abstract, abstract_source = found, source
    text = " ".join(part for part in (title, abstract) if part)
    terms = query_terms(query)
    preview = {
        "abstract": abstract,
        "abstract_source": abstract_source,
        "abstract_lookup": lookup_info,
        "study_designs": study_designs(text),
        "scale": scale_facts(abstract or ""),
        "query_terms": terms,
        "matched_terms": [term for term in terms if _term_present(term, text)],
        "method": PREVIEW_METHOD,
        "points": [],
        "structured": False,
    }
    if abstract:
        preview.update(key_points(abstract))
    return preview
