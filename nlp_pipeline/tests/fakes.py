"""
Offline stand-ins for the Google services used by the pipelines.

They replace the SDK classes (`aiplatform.Endpoint` and `storage.Client`) rather than our own code, so
payload generation, validation, response handling and publishing are all still exercised by the tests.

The predictions are simple deterministic rules. They respect the contract of the real endpoints (see
`nlp_pipeline/schema/vertexai`) but say nothing about the quality of the real models.
"""

import re
from datetime import datetime
from itertools import combinations
from types import SimpleNamespace
from typing import Callable, Dict, List

from google.api_core.exceptions import NotFound

from nlp_pipeline.settings import DE_ENDPOINT_NAME, NEL_ENDPOINT_NAME, NER_ENDPOINT_NAME, RE_ENDPOINT_NAME

FAKE_VERSION = "0.0.1"

# Organisations the fake NER recognises, and the vid the fake NEL links them to. None = can't be linked.
KNOWN_ORGS = {
    "Boeing": "boeing-vid",
    "Facebook": "facebook-vid",
    "Google": "google-vid",
    "Lufthansa Cargo": "lufthansacargo-vid",
    "Samsung": "samsung-vid",
    "Unlinkable Ltd": None,
}
ORG_PATTERN = re.compile(r"\b(" + "|".join(re.escape(org) for org in KNOWN_ORGS) + r")\b")
SUPPLY_PATTERN = re.compile(r"\bsuppl(y|ies|ied|ying)\b", re.IGNORECASE)
DATE_PATTERN = re.compile(
    r"\b(\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4})\b"
)


def predict_ner(instance: Dict) -> List[Dict]:
    """Tag every known organisation in the text."""
    text = instance["text"]
    entities = []
    for idx, match in enumerate(ORG_PATTERN.finditer(text)):
        token_start = len(text[: match.start()].split())
        entities.append(
            {
                "id": idx,
                "text": match.group(),
                "type": "ORG",
                "token_start": token_start,
                "token_end": token_start + len(match.group().split()),
                "start_pos": match.start(),
                "end_pos": match.end(),
                "ner_score": 0.99,
                "ner_version": FAKE_VERSION,
            }
        )
    return entities


def predict_re(instance: Dict) -> List[Dict]:
    """Relate two entities when a form of the verb "supply" sits between them."""
    relations = []
    for left, right in combinations(instance["annotation"]["entities"], 2):
        if SUPPLY_PATTERN.search(instance["text"][left["end_pos"] : right["start_pos"]]):
            relations.append(
                {
                    "from": left["id"],
                    "to": right["id"],
                    "label": "Supply1",
                    "class": 1,
                    "re_score": 0.96,
                    "re_version": FAKE_VERSION,
                }
            )
    return relations


def predict_nel(instance: Dict) -> List[Dict]:
    """Link entities to a vid, dropping any whose position doesn't match the text."""
    linked = []
    for entity in instance["annotation"]["entities"]:
        if instance["text"][entity["start_pos"] : entity["end_pos"]] != entity["text"]:
            continue

        vid = KNOWN_ORGS.get(entity["text"])
        linked.append(
            {
                **entity,
                "vid": vid,
                "display_name": entity["text"] if vid else None,
                "nel_score": 1.0 if vid else 0.0,
                "nel_version": FAKE_VERSION,
            }
        )
    return linked


def predict_de(instance: Dict) -> Dict:
    """Use the first date written like "23 June 2009"."""
    prediction = {"date": None, "year": None, "score": None, "de_version": FAKE_VERSION}
    match = DATE_PATTERN.search(instance["text"])
    if match:
        date = datetime.strptime(match.group(), "%d %B %Y")
        prediction.update({"date": date.strftime("%Y-%m-%d"), "year": date.year, "score": 0.9})
    return prediction


PREDICTORS: Dict[str, Callable] = {
    NER_ENDPOINT_NAME: predict_ner,
    RE_ENDPOINT_NAME: predict_re,
    NEL_ENDPOINT_NAME: predict_nel,
    DE_ENDPOINT_NAME: predict_de,
}


class FakeEndpoint:
    """Replaces `google.cloud.aiplatform.Endpoint`. An endpoint's id is simply its display name."""

    def __init__(self, endpoint_name: str) -> None:
        self.name = endpoint_name

    @classmethod
    def list(cls, filter: str) -> List["FakeEndpoint"]:
        name = filter.split("=", 1)[1]
        return [cls(name)] if name in PREDICTORS else []

    def predict(self, instances: List[Dict]) -> SimpleNamespace:
        predictions = {}
        for instance in instances:
            prediction = PREDICTORS[self.name](instance)
            # the RE endpoint leaves out sentences that have no relations
            if prediction or self.name != RE_ENDPOINT_NAME:
                predictions[instance["id"]] = prediction
        return SimpleNamespace(predictions=[predictions])


class OfflineModel:
    """
    Replaces the Vertex AI text and embedding models. Lets tasks be created offline, but not query the model.
    """

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name

    def _unavailable(self, *args, **kwargs):
        raise RuntimeError(f"{self.model_name} isn't available offline. Mark this test with @pytest.mark.live")

    predict = batch_predict = get_embeddings = _unavailable


class FakeBlob:
    def __init__(self, bucket: "FakeBucket", name: str) -> None:
        self._bucket = bucket
        self.name = name

    @property
    def size(self) -> int:
        return len(self._bucket.objects[self.name])

    def exists(self) -> bool:
        return self.name in self._bucket.objects

    def upload_from_filename(self, filename: str) -> None:
        with open(filename, "rb") as f:
            self._bucket.objects[self.name] = f.read()

    def download_to_filename(self, filename: str) -> None:
        if not self.exists():
            raise NotFound(f"{self._bucket.name}/{self.name}")
        with open(filename, "wb") as f:
            f.write(self._bucket.objects[self.name])

    def download_as_bytes(self) -> bytes:
        return self._bucket.objects[self.name]

    def delete(self) -> None:
        del self._bucket.objects[self.name]


class FakeBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self.objects: Dict[str, bytes] = {}

    def blob(self, name: str) -> FakeBlob:
        return FakeBlob(self, name)

    def list_blobs(self, prefix: str = "") -> List[FakeBlob]:
        return [FakeBlob(self, name) for name in sorted(self.objects) if name.startswith(prefix)]


class FakeStorageClient:
    """Replaces `google.cloud.storage.Client`. Buckets live in memory and are shared by all clients."""

    buckets: Dict[str, FakeBucket] = {}

    def __init__(self, project: str = None) -> None:
        self.project = project

    def bucket(self, name: str) -> FakeBucket:
        return self.buckets.setdefault(name, FakeBucket(name))

    get_bucket = bucket
