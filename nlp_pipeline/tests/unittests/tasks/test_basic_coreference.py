import pytest

from nlp_pipeline.tasks.basic_coreference import BasicCoreference, resolve_first_person


@pytest.fixture
def edgar_article_batch_1(basic_article):
    basic_article["text"] = "We are a company that makes things."
    basic_article["metadata"] = {"extra_edgar_info": {"query_result": {"companyName": "Intel Inc."}}}
    batch = {"batch_id": "1", "articles": [basic_article]}
    return batch


@pytest.fixture
def edgar_article_batch_2(basic_article):
    basic_article["text"] = "American Express' credit cards are ok. We do banking things."
    basic_article["metadata"] = {"extra_edgar_info": {"query_result": {"companyName": "American Express"}}}
    batch = {"batch_id": "1", "articles": [basic_article]}
    return batch


@pytest.fixture
def edgar_article_batch_3(basic_article):
    basic_article["text"] = "Google's search engine is famous. We search things."
    basic_article["metadata"] = {"extra_edgar_info": {"query_result": {"companyName": "Google"}}}
    batch = {"batch_id": "1", "articles": [basic_article]}
    return batch


@pytest.mark.parametrize(
    "input, expected",
    [
        ("edgar_article_batch_1", "Intel Inc. are a company that makes things."),
        ("edgar_article_batch_2", "American Express' credit cards are ok. American Express do banking things."),
        ("edgar_article_batch_3", "Google's search engine is famous. Google search things."),
    ],
)
def test_basic_coreference(input, expected, request):
    batch = request.getfixturevalue(input)
    result = BasicCoreference().run(batch)

    assert result["articles"][-1]["text"] == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Our products are sold by us.", "Acme's products are sold by Acme."),
        ("The choice is ours.", "The choice is Acme's."),
        ("We're growing and we’ve hired.", "Acme are growing and Acme have hired."),
        ("WE SELL TOYS", "Acme SELL TOYS"),
        # whitespace matters to Segmentation
        ("Item 1.   We sell toys.\n\nItem 2.", "Item 1.   Acme sell toys.\n\nItem 2."),
        # not pronouns
        ("The US economy and U.S. law", "The US economy and U.S. law"),
        ("us-gaap, us.example.com, power, trust, hours", "us-gaap, us.example.com, power, trust, hours"),
        ("", ""),
    ],
)
def test_resolve_first_person(text, expected):
    assert resolve_first_person(text, "Acme") == expected


def test_resolve_first_person_name_ending_in_s():
    assert resolve_first_person("Our toys", "Acme Toys") == "Acme Toys' toys"


def test_resolve_first_person_name_with_special_characters():
    assert resolve_first_person("We sell", r"A\1 & Co.") == r"A\1 & Co. sell"
