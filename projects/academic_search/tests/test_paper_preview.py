"""Quick-preview key points, DOI-only abstract lookup, and the preview endpoint."""

from unittest.mock import Mock

import requests

from academic_search.config import Config
from academic_search.paper_preview import AbstractLookup, build_preview, key_points, split_sentences
from academic_search.service import get_abstract_lookup
from academic_search.tests.test_service import make_client

UNSTRUCTURED = (
    "Climate policy is debated worldwide. This study examines how carbon taxes affect firm investment. "
    "We use survey data from 1,204 firms in Turkey collected from 2015 to 2022. "
    "Results show that taxed firms increased green investment by 12%. "
    "These findings have implications for policy makers. A limitation is that the sample covers one country."
)


def sentences_of(preview):
    return [sentence for point in preview["points"] for sentence in point["sentences"]]


def test_unstructured_abstract_groups_verbatim_sentences_into_reading_sections():
    preview = build_preview("Carbon taxes and firm investment", UNSTRUCTURED, None, "carbon tax investment", None)

    sections = {point["key"]: point["sentences"] for point in preview["points"]}
    assert sections["aim"] == ["This study examines how carbon taxes affect firm investment."]
    assert sections["data"] == ["We use survey data from 1,204 firms in Turkey collected from 2015 to 2022."]
    assert sections["results"] == ["Results show that taxed firms increased green investment by 12%."]
    assert sections["limitations"] == ["A limitation is that the sample covers one country."]
    # Key points are quotations, never rewritten text.
    assert all(sentence in UNSTRUCTURED for sentence in sentences_of(preview))
    assert preview["structured"] is False
    assert preview["method"] == "derived:abstract-sentence-rules-v1"
    assert preview["scale"] == ["1,204 firms", "from 2015 to 2022"]
    assert "Survey / questionnaire" in preview["study_designs"]
    assert preview["matched_terms"] == ["carbon", "tax", "investment"]
    assert preview["abstract_source"] == "search result"


def test_structured_abstract_uses_its_own_section_headings():
    abstract = ("BACKGROUND: Carbon pricing is spreading. METHODS: We estimate a panel model for 38 countries, "
                "e.g. with fixed effects. RESULTS: Emissions fell by 4.2% (p < 0.05). "
                "CONCLUSIONS: Coverage should be extended.")

    result = key_points(abstract)

    assert result["structured"] is True
    assert [(point["label"], point["sentences"]) for point in result["points"]] == [
        ("Background", ["Carbon pricing is spreading."]),
        ("Method", ["We estimate a panel model for 38 countries, e.g. with fixed effects."]),
        ("Findings", ["Emissions fell by 4.2% (p < 0.05)."]),
        ("Conclusion & implications", ["Coverage should be extended."]),
    ]


def test_a_heading_word_inside_a_sentence_is_not_a_section():
    result = key_points("We collected survey data: 300 firms answered. Results: adoption rose.")
    assert result["structured"] is False


def test_publisher_boilerplate_is_not_a_key_point():
    abstract = (UNSTRUCTURED + " Data Availability: Data are available from the sources cited in the text."
                " © 2025 Elsevier Ltd. All rights reserved.")
    preview = build_preview("Carbon taxes", abstract, None, "", None)
    assert not any("Data Availability" in sentence or "©" in sentence for sentence in sentences_of(preview))
    assert preview["abstract"] == abstract


def test_sentence_splitter_keeps_abbreviations_and_decimals_together():
    assert split_sentences("Smith et al. found X. Values rose to 3.5 vs. 2.1 in Fig. 2. Next one.") == [
        "Smith et al. found X.", "Values rose to 3.5 vs. 2.1 in Fig. 2.", "Next one.",
    ]


def test_missing_abstract_is_looked_up_by_doi_in_order_and_cached():
    lookup = AbstractLookup(Config())
    lookup._from_openalex = Mock(return_value=None)
    lookup._from_crossref = Mock(return_value="  An   abstract from Crossref. ")
    lookup._from_semantic_scholar = Mock()

    preview = build_preview("Paper", None, "https://doi.org/10.1000/ABC", "", lookup)
    again = build_preview("Paper", "", "10.1000/abc", "", lookup)

    assert preview["abstract"] == "An abstract from Crossref."
    assert preview["abstract_source"] == "Crossref"
    assert preview["abstract_lookup"] == {"attempted": True, "by": "doi", "attempts": [
        {"source": "OpenAlex", "status": "not_found"}, {"source": "Crossref", "status": "found"},
    ]}
    lookup._from_openalex.assert_called_once_with("10.1000/abc")
    lookup._from_semantic_scholar.assert_not_called()
    assert again["abstract_source"] == "Crossref"
    assert lookup._from_crossref.call_count == 1


def test_lookup_failures_are_reported_and_not_cached():
    lookup = AbstractLookup(Config())
    lookup._from_openalex = Mock(side_effect=requests.exceptions.Timeout())
    lookup._from_crossref = Mock(return_value=None)
    lookup._from_semantic_scholar = Mock(side_effect=requests.exceptions.ConnectionError())

    preview = build_preview("Paper", None, "10.1000/xyz", "", lookup)
    build_preview("Paper", None, "10.1000/xyz", "", lookup)

    assert preview["abstract"] is None and preview["points"] == []
    assert [attempt["status"] for attempt in preview["abstract_lookup"]["attempts"]] == [
        "failed", "not_found", "failed",
    ]
    assert lookup._from_openalex.call_count == 2


def test_papers_without_a_doi_are_never_matched_by_title():
    lookup = Mock()
    preview = build_preview("A title only paper", None, None, "", lookup)
    assert preview["abstract"] is None
    assert preview["abstract_lookup"] == {"attempted": False, "attempts": []}
    lookup.find.assert_not_called()


def test_preview_endpoint_returns_key_points_and_validates_input():
    client, _, _ = make_client()
    lookup = Mock()
    lookup.find.return_value = (UNSTRUCTURED, "OpenAlex", [{"source": "OpenAlex", "status": "found"}])
    client.app.dependency_overrides[get_abstract_lookup] = lambda: lookup

    response = client.post("/api/v1/papers/preview", json={
        "title": "Carbon taxes", "abstract": None, "doi": "10.1000/x", "query": "green investment",
    })

    assert response.status_code == 200
    body = response.json()
    assert body["abstract_source"] == "OpenAlex"
    assert {point["key"] for point in body["points"]} >= {"aim", "results"}
    assert body["matched_terms"] == ["green", "investment"]
    assert client.post("/api/v1/papers/preview", json={"title": "x", "abstract": "a" * 30001}).status_code == 422
