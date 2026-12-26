"""
Runs the whole Directory Reader pipeline in-process: GCS download -> Segmentation -> NER -> RE -> NEL -> DE ->
Publish. Celery runs the chain eagerly, and Vertex AI and GCS are replaced by `nlp_pipeline.tests.fakes`.
"""

import io
import json
import tarfile
from typing import Dict, List

import pytest
from google.cloud import storage

from nlp_pipeline.celery_app import app
from nlp_pipeline.constants import PipelineOutputs
from nlp_pipeline.tasks.directory_reader import DirectoryReader
from nlp_pipeline.tasks.segmentation import Segmentation

SOURCE_BUCKET = "source-bucket"
SAMPLE_ARCHIVE = "nlp_pipeline/tests/data/integration/b97f8a8528527787a2578db79355581c_trimmed.tar"

SUPPLY_HTML = """<!--{"timestamp": 1615413290, "url": "https://www.example.com/supply"}-->
<html><body>
<p>Published on 23 June 2009 by the newsroom of our magazine.</p>
<p>Samsung is supplying Facebook with thousands of pencils this year – worth €5 million.</p>
<p>Google and Boeing were both mentioned at the same conference yesterday.</p>
<p>Unlinkable Ltd supplies Boeing with replacement parts for older aircraft.</p>
</body></html>"""

NO_ENTITIES_HTML = """<!--{"timestamp": 1615413290, "url": "https://www.example.com/gardening"}-->
<html><body>
<p>Growing tomatoes at home is easier than most people think it is.</p>
<p>Water the plants every morning and keep them in a sunny place.</p>
</body></html>"""


@pytest.fixture(autouse=True)
def forget_seen_sentences(monkeypatch):
    """
    The registered Segmentation task drops sentences it has already seen, including in previous tests
    """
    monkeypatch.setattr(app.tasks["Segmentation"], "fingerprint_store", Segmentation().fingerprint_store)


@pytest.fixture(autouse=True)
def eager_celery():
    """
    Run chained tasks immediately, in this process, and raise their errors
    """
    previous = {key: app.conf[key] for key in ("task_always_eager", "task_eager_propagates")}
    app.conf.update(task_always_eager=True, task_eager_propagates=True)
    yield
    app.conf.update(previous)


def upload_archive(files: Dict[str, str]) -> str:
    """
    Put a .tar.bz2 of html files in the source bucket and return its key
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as tar:
        for name, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(f"crawl/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

    key = "crawls/crawl.tar.bz2"
    storage.Client().bucket(SOURCE_BUCKET).objects[key] = buffer.getvalue()
    return key


def published_batches() -> List[Dict]:
    """
    Unpack every batch the pipeline published
    """
    output = PipelineOutputs.crawled.value.get_config_from_environment()
    batches = []
    for blob in storage.Client().get_bucket(output["bucket"]).list_blobs(prefix=output["path"]):
        with tarfile.open(fileobj=io.BytesIO(blob.download_as_bytes()), mode="r:gz") as tar:
            for member in tar.getmembers():
                batches.append(json.loads(tar.extractfile(member).read().decode("utf-8")))
    return batches


def test_pipeline_publishes_enriched_articles():
    key = upload_archive({"supply.html": SUPPLY_HTML, "gardening.html": NO_ENTITIES_HTML, "notes.txt": "not html"})

    assert DirectoryReader().run(SOURCE_BUCKET, key, 10) == "folder processed"

    batches = published_batches()
    assert len(batches) == 1
    assert batches[0]["source_file"] == key

    # the article without entities is dropped
    assert len(batches[0]["articles"]) == 1
    article = batches[0]["articles"][0]
    assert article["original_html_file"] == "supply.html"
    assert article["metadata"]["date"] == "2009-06-23"
    assert article["metadata"]["year"] == 2009

    # only sentences with a relation are kept
    first, second = article["sentences"]
    assert first["text"] == "Samsung is supplying Facebook with thousands of pencils this year – worth €5 million."
    assert [(e["text"], e["vid"]) for e in first["entities"]] == [
        ("Samsung", "samsung-vid"),
        ("Facebook", "facebook-vid"),
    ]
    assert [(r["from"], r["to"], r["label"]) for r in first["relations"]] == [(0, 1, "Supply1")]
    assert [(e["text"], e["vid"]) for e in second["entities"]] == [("Unlinkable Ltd", None), ("Boeing", "boeing-vid")]


def test_pipeline_splits_into_batches():
    other_html = """<html><body><p>Last winter Google supplied Samsung with several new data centres.</p>
<p>The deal was announced by both companies on a cold morning.</p></body></html>"""
    key = upload_archive({"a.html": SUPPLY_HTML, "b.html": other_html})

    DirectoryReader().run(SOURCE_BUCKET, key, 1)

    published = [[article["original_html_file"] for article in batch["articles"]] for batch in published_batches()]
    assert sorted(published) == [["a.html"], ["b.html"]]


def test_pipeline_publishes_nothing_without_relations():
    key = upload_archive({"gardening.html": NO_ENTITIES_HTML})

    DirectoryReader().run(SOURCE_BUCKET, key, 10)

    assert published_batches() == []


def test_pipeline_with_real_crawl(monkeypatch):
    """
    Real crawled pages, to cover html that is messier than the examples above
    """
    key = "crawls/sample.tar"
    storage.Client().bucket(SOURCE_BUCKET).blob(key).upload_from_filename(SAMPLE_ARCHIVE)
    sent = []
    chain_tasks = DirectoryReader.chain_tasks

    def spy(self, batch):
        sent.append(len(batch["articles"]))
        return chain_tasks(self, batch)

    monkeypatch.setattr(DirectoryReader, "chain_tasks", spy)

    assert DirectoryReader().run(SOURCE_BUCKET, key, 2) == "folder processed"
    assert sum(sent) > 0
    assert max(sent) <= 2
