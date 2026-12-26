"""
Task: Basic Coreference Resolution

This Celery task performs coreference resolution on a batch of articles.
Company filings refer to the company that wrote them as "we", "our" and "us". These are replaced with the
company's name, taken from the metadata, so later tasks can find relations that involve it.
"""

import re

from celery.utils.log import get_task_logger

from nlp_pipeline.celery_app import app
from nlp_pipeline.schema.directory_reader import RawArticleBatch

logger = get_task_logger(__name__)

CONTRACTIONS = {"re": "are", "ve": "have", "ll": "will", "d": "would"}

# "US" and "Us" aren't matched as they usually mean the country or a name. The lookarounds avoid partial matches
# in things like "us-gaap" and "us.example.com".
FIRST_PERSON = re.compile(
    r"(?<![\w./@-])"
    r"(?:(?P<subject>We|we|WE)(?:['’](?P<contraction>re|ve|ll|d))?|(?P<possessive>Ours?|ours?|OURS?)|(?P<object>us))"
    r"(?![\w/@-]|\.\w)"
)


def resolve_first_person(text: str, company_name: str) -> str:
    """
    Replace first person plural pronouns with the company's name. The rest of the text, including whitespace,
    is left as is.

    Args:
        text (str): The text to resolve.
        company_name (str): The company the text was written by.

    Returns:
        str: The resolved text.
    """
    possessive_name = f"{company_name}'" if company_name.endswith("s") else f"{company_name}'s"

    def replace(match: re.Match) -> str:
        if match["possessive"]:
            return possessive_name
        if match["contraction"]:
            return f"{company_name} {CONTRACTIONS[match['contraction']]}"
        return company_name

    return FIRST_PERSON.sub(replace, text)


class BasicCoreference(app.Task):
    name = "Basic Coreference"

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)

    def get_company_name(self, article):
        company_name = article["metadata"]["extra_edgar_info"]["query_result"]["companyName"]
        return company_name

    def run(self, input: RawArticleBatch) -> RawArticleBatch:
        articles = []
        for article in input["articles"]:
            article["text"] = resolve_first_person(article["text"], self.get_company_name(article))
            articles.append(article)

        input["articles"] = articles
        logger.info(f"{self.name} batch: {input['batch_id']} done.")
        return input


app.register_task(BasicCoreference())
