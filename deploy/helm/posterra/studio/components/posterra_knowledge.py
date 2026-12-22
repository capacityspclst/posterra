import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any

import httpx
from lfx.custom.custom_component.component import Component
from lfx.inputs.inputs import DropdownInput, HandleInput, IntInput, MessageTextInput, StrInput
from lfx.schema.data import Data
from lfx.schema.message import Message
from lfx.template.field.base import Output
from posterra_client import PosterraError, alias_names, check_alias, flow_id_of, flow_key, gateway_url

CHUNK = 900
OVERLAP = 150
BATCH = 32
WORD = re.compile(r"[a-z0-9]{2,}")


def _texts(items: Any) -> list[tuple[str, str]]:
    """(source, text) pairs from Data, DataFrame, Message or plain strings."""
    out: list[tuple[str, str]] = []
    for item in items if isinstance(items, list) else [items]:
        if item is None:
            continue
        if hasattr(item, "to_data_list"):  # DataFrame
            out.extend(_texts(item.to_data_list()))
            continue
        if isinstance(item, Message):
            out.append(("message", item.text or ""))
            continue
        if isinstance(item, Data):
            meta = item.data or {}
            source = str(meta.get("file_path") or meta.get("source") or meta.get("file_name") or "document")
            out.append((Path(source).name, item.get_text() or ""))
            continue
        out.append(("text", str(item)))
    return [(s, t) for s, t in out if t and t.strip()]


def _chunks(text: str) -> list[str]:
    """Split text into pieces of about CHUNK characters, ending at a line or sentence
    where one is near, with OVERLAP characters shared between pieces.
    """
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) <= CHUNK:
        return [text]
    pieces, start = [], 0
    while start < len(text):
        end = min(len(text), start + CHUNK)
        if end < len(text):
            cut = max(text.rfind("\n", start + CHUNK // 2, end), text.rfind(". ", start + CHUNK // 2, end))
            end = cut + 1 if cut > 0 else end
        pieces.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
    return [p for p in pieces if p]


def _cosine(a: list[float], b: list[float]) -> float:
    """The cosine similarity of two vectors."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def _keyword_score(query: str, text: str) -> float:
    """A plain keyword score: the share of the query's words in the text, plus a little
    for how often they appear.
    """
    q = set(WORD.findall(query.lower()))
    if not q:
        return 0.0
    words = WORD.findall(text.lower())
    if not words:
        return 0.0
    hits = sum(1 for w in words if w in q)
    return len(q & set(words)) / len(q) + hits / (len(words) + 20)


class PosterraKnowledgeComponent(Component):
    """A Studio component that searches the documents connected to it, with embeddings
    from the gateway when it can and keyword search when it can't.
    """

    display_name = "Posterra Knowledge"
    description = (
        "Search your documents. Connect files (for example from Read File), then let an agent use it as a tool "
        "or pass it a question."
    )
    icon = "library"
    name = "PosterraKnowledge"

    inputs = [
        HandleInput(
            name="documents",
            display_name="Documents",
            info="Text from Read File, a URL loader or any component that outputs Data, a table or a message.",
            input_types=["Data", "DataFrame", "Message"],
            is_list=True,
            required=True,
        ),
        MessageTextInput(
            name="query",
            display_name="Question",
            info="What to look for. When an agent uses this as a tool, the agent fills this in.",
            tool_mode=True,
        ),
        StrInput(
            name="collection",
            display_name="Collection name",
            info="Documents with the same name are indexed once and reused.",
            value="my-documents",
        ),
        IntInput(name="top_k", display_name="Passages to return", value=4, advanced=True),
        DropdownInput(
            name="embedding_model",
            display_name="Embedding model",
            info="Used to find passages by meaning. If it isn't available, Posterra falls back to keyword search.",
            options=["embed-default"],
            value="embed-default",
            refresh_button=True,
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="Passages", name="passages", method="search"),
        Output(display_name="Passages as data", name="passages_data", method="search_data"),
    ]

    def update_build_config(self, build_config: dict, field_value: Any, field_name: str | None = None) -> dict:
        """Offer the embedding aliases this installation has, keeping the choice valid."""
        if field_name in (None, "embedding_model"):
            options = alias_names("embedding", ["embed-default"])
            build_config["embedding_model"]["options"] = options
            if build_config["embedding_model"].get("value") not in options:
                build_config["embedding_model"]["value"] = options[0]
        return build_config

    # ------------------------------------------------------------ storage
    def _posterra_store(self) -> Path:
        """The JSON file that holds this agent's collection, made safe as a path."""
        root = Path(os.environ.get("LANGFLOW_CONFIG_DIR") or "/tmp") / "posterra-knowledge"
        flow = re.sub(r"[^A-Za-z0-9_-]", "", flow_id_of(self) or "shared")[:64] or "shared"
        name = re.sub(r"[^A-Za-z0-9_-]", "-", (self.collection or "my-documents").strip())[:80] or "my-documents"
        path = root / flow / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _posterra_embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embeddings for the texts, in batches through the gateway with the agent's
        own key. None when they can't be had, so the caller falls back to keywords.
        """
        try:
            info = flow_key(flow_id_of(self))
            check_alias(info, self.embedding_model)
            url = f"{gateway_url()}/embeddings"
        except PosterraError as exc:
            self.log(f"Embeddings unavailable, using keyword search: {exc}")
            return None
        vectors: list[list[float]] = []
        try:
            for i in range(0, len(texts), BATCH):
                r = httpx.post(
                    url,
                    headers={"Authorization": f"Bearer {info['key']}"},
                    json={"model": self.embedding_model, "input": texts[i : i + BATCH]},
                    timeout=120.0,
                )
                r.raise_for_status()
                vectors.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"]))
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            self.log(f"Embeddings failed, using keyword search: {exc}")
            return None
        return vectors

    def _posterra_index(self) -> dict[str, Any]:
        """The collection, brought up to date: new or changed documents are chunked and
        embedded, removed ones dropped, and everything starts again if the embedding
        model changed.
        """
        path = self._posterra_store()
        store: dict[str, Any] = {"model": self.embedding_model, "docs": {}}
        if path.exists():
            try:
                store = json.loads(path.read_text())
            except ValueError:
                pass
        if store.get("model") != self.embedding_model:
            store = {"model": self.embedding_model, "docs": {}}
        incoming = _texts(self.documents)
        seen: set[str] = set()
        changed = False
        for source, text in incoming:
            digest = hashlib.sha256(text.encode()).hexdigest()
            seen.add(digest)
            doc = store["docs"].get(digest)
            if doc and (doc.get("vectors") or doc.get("keyword_only")):
                continue
            chunks = _chunks(text)
            vectors = self._posterra_embed(chunks)
            store["docs"][digest] = {
                "source": source,
                "chunks": chunks,
                "vectors": vectors or [],
                "keyword_only": vectors is None,
            }
            changed = True
        for digest in list(store["docs"]):
            if digest not in seen:
                del store["docs"][digest]
                changed = True
        if changed:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(store))
            tmp.replace(path)
        return store

    # ------------------------------------------------------------ search
    def _posterra_find(self) -> list[dict[str, Any]]:
        """The chunks that best match the question, best first, top_k of them."""
        query = (self.query or "").strip()
        if not query:
            raise ValueError("Ask a question to search the documents.")
        store = self._posterra_index()
        docs = store["docs"].values()
        if not docs:
            return []
        qvec = None
        if any(d.get("vectors") for d in docs):
            got = self._posterra_embed([query])
            qvec = got[0] if got else None
        scored = []
        for d in docs:
            for i, chunk in enumerate(d["chunks"]):
                if qvec is not None and d.get("vectors"):
                    score = _cosine(qvec, d["vectors"][i])
                else:
                    score = _keyword_score(query, chunk)
                scored.append({"source": d["source"], "text": chunk, "score": round(score, 4)})
        scored.sort(key=lambda r: r["score"], reverse=True)
        return scored[: max(1, int(self.top_k or 4))]

    def search(self) -> Message:
        """The best matches as numbered text with their sources, for an agent or a
        chat.
        """
        results = self._posterra_find()
        if not results:
            text = "No documents are connected yet."
        else:
            text = "\n\n".join(f"[{i}] ({r['source']})\n{r['text']}" for i, r in enumerate(results, 1))
        self.status = f"{len(results)} passages"
        return Message(text=text)

    def search_data(self) -> list[Data]:
        """The best matches as data, with source, text and score."""
        return [Data(data=r) for r in self._posterra_find()]
