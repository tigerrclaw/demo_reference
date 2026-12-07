from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import ssl
import threading
import time
import uuid
from pathlib import Path

# Корп. прокси с self-signed cert ломает загрузку модели с HuggingFace/CDN.
if os.getenv("PYTHONHTTPSVERIFY", "1") == "0":
    ssl._create_default_https_context = ssl._create_unverified_context
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    try:
        import urllib3

        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass
    try:
        import requests

        _req = requests.Session.request

        def _insecure_request(self, method, url, **kwargs):  # type: ignore[no-untyped-def]
            kwargs.setdefault("verify", False)
            return _req(self, method, url, **kwargs)

        requests.Session.request = _insecure_request  # type: ignore[method-assign]
    except Exception:
        pass

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import (
    CreateAlias,
    CreateAliasOperation,
    DeleteAlias,
    DeleteAliasOperation,
    Distance,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

log = logging.getLogger(__name__)

# Та же multilingual MiniLM, что в М4; FastEmbed/ONNX — без тяжёлого torch в образе.
MODEL_NAME = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
ALIAS = "promtech"
COLLECTION_PREFIX = "promtech_chunks"
KEEP_COLLECTIONS = 2
CHUNK_SIZE = 600
OVERLAP = 150
TOP_K = 3
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.25"))
NAMESPACE = uuid.UUID("6f8a9c2e-3d51-4b7a-9f10-2c4d6e8b0a13")

_lock = threading.Lock()
_model: TextEmbedding | None = None
_client: QdrantClient | None = None
_vector_size: int | None = None
_ready = False


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    if overlap >= size:
        raise ValueError("overlap должен быть меньше size, иначе шаг окна будет нулевым")
    step = size - overlap
    chunks: list[str] = []
    start = 0
    while start < len(text):
        piece = text[start : start + size]
        if piece.strip():
            chunks.append(piece)
        start += step
    return chunks


def _load_records(data_dir: Path) -> list[dict]:
    corpus = data_dir / "corpus"
    items: list[dict] = []
    for path in sorted(corpus.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc_id = doc.get("doc_id", path.stem)
        for record_no, rec in enumerate(doc.get("records", [])):
            text = (rec.get("text") or "").strip()
            if not text:
                continue
            items.append(
                {
                    "doc_id": doc_id,
                    "type": doc.get("type") or "",
                    "title": doc.get("title", doc_id),
                    "equipment": doc.get("equipment") or [],
                    "version": doc.get("version") or "",
                    "date": doc.get("date") or "",
                    "page": rec.get("page"),
                    "section": rec.get("section") or "",
                    "record_no": record_no,
                    "text": text,
                }
            )
    return items


def _chunk_id(record: dict, chunk_no: int) -> str:
    key = (
        f"{record['doc_id']}|{record.get('record_no')}|{record.get('page')}"
        f"|{record.get('section')}|{chunk_no}"
    )
    return str(uuid.uuid5(NAMESPACE, key))


def _build_chunks(records: list[dict]) -> list[dict]:
    chunks: list[dict] = []
    for record in records:
        pieces = chunk_text(record["text"], CHUNK_SIZE, OVERLAP)
        for chunk_no, piece in enumerate(pieces):
            chunks.append(
                {
                    "id": _chunk_id(record, chunk_no),
                    "payload": {
                        "doc_id": record["doc_id"],
                        "type": record["type"],
                        "title": record["title"],
                        "equipment": record["equipment"],
                        "version": record["version"],
                        "date": record["date"],
                        "page": record["page"],
                        "section": record["section"],
                        "chunk_no": chunk_no,
                        "text": piece,
                    },
                }
            )
    return chunks


def _corpus_fingerprint(data_dir: Path) -> str:
    h = hashlib.sha256()
    for path in sorted((data_dir / "corpus").glob("*.json")):
        h.update(path.name.encode("utf-8"))
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _get_model() -> TextEmbedding:
    global _model, _vector_size
    if _model is None:
        log.info("Loading embedding model %s", MODEL_NAME)
        _model = TextEmbedding(model_name=MODEL_NAME)
        probe = next(_model.embed(["probe"]))
        _vector_size = len(probe)
    return _model


def _embed_texts(texts: list[str]) -> list[list[float]]:
    model = _get_model()
    return [vec.tolist() for vec in model.embed(texts)]


def _get_client() -> QdrantClient:
    global _client
    if _client is None:
        _client = QdrantClient(url=QDRANT_URL)
    return _client


def _alias_exists(client: QdrantClient) -> bool:
    try:
        aliases = client.get_aliases().aliases
        return any(a.alias_name == ALIAS for a in aliases)
    except Exception:
        return False


def _switch_alias(client: QdrantClient, collection: str) -> None:
    client.update_collection_aliases(
        change_aliases_operations=[
            DeleteAliasOperation(delete_alias=DeleteAlias(alias_name=ALIAS)),
            CreateAliasOperation(
                create_alias=CreateAlias(collection_name=collection, alias_name=ALIAS)
            ),
        ]
    )


def _drop_old_collections(client: QdrantClient, keep: int) -> None:
    ours = sorted(
        c.name
        for c in client.get_collections().collections
        if c.name.startswith(COLLECTION_PREFIX)
    )
    for name in ours[:-keep]:
        client.delete_collection(name)


def _build_index(client: QdrantClient, data_dir: Path) -> None:
    global _vector_size
    records = _load_records(data_dir)
    chunks = _build_chunks(records)
    if not chunks:
        raise RuntimeError("нарезка не дала ни одного чанка")

    log.info("Indexing corpus: %s records -> %s chunks", len(records), len(chunks))
    vectors = _embed_texts([c["payload"]["text"] for c in chunks])
    if _vector_size is None:
        _vector_size = len(vectors[0])

    collection = f"{COLLECTION_PREFIX}_{time.strftime('%Y%m%d_%H%M%S')}"
    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=_vector_size, distance=Distance.COSINE),
    )
    for field in ("type", "doc_id", "equipment"):
        client.create_payload_index(
            collection_name=collection,
            field_name=field,
            field_schema=PayloadSchemaType.KEYWORD,
        )
    client.upsert(
        collection_name=collection,
        points=[
            PointStruct(id=c["id"], vector=v, payload=c["payload"])
            for c, v in zip(chunks, vectors)
        ],
        wait=True,
    )
    _switch_alias(client, collection)
    _drop_old_collections(client, KEEP_COLLECTIONS)

    manifest = {
        "alias": ALIAS,
        "collection": collection,
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": MODEL_NAME,
        "backend": "fastembed",
        "vector_size": _vector_size,
        "chunk_size": CHUNK_SIZE,
        "overlap": OVERLAP,
        "chunks": len(chunks),
        "corpus_fingerprint": _corpus_fingerprint(data_dir),
    }
    (data_dir / "index_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    log.info("Index ready: alias=%s collection=%s chunks=%s", ALIAS, collection, len(chunks))


def ensure_index(data_dir: Path) -> None:
    """Строит индекс в Qdrant, если алиаса ещё нет."""
    global _ready
    with _lock:
        if _ready and _alias_exists(_get_client()):
            return
        client = _get_client()
        for attempt in range(30):
            try:
                client.get_collections()
                break
            except Exception as e:
                if attempt == 29:
                    raise RuntimeError(f"Qdrant недоступен: {QDRANT_URL}") from e
                time.sleep(2)
        if not _alias_exists(client):
            _build_index(client, data_dir)
        else:
            _get_model()
        _ready = True


def _clean_excerpt(text: str, max_len: int = 720) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"^#+\s*", "", raw.strip())
        line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        line = re.sub(r"^[-*]\s+", "• ", line)
        line = line.strip()
        if not line or line == "---":
            continue
        lines.append(line)
    body = "\n".join(lines)
    if len(body) <= max_len:
        return body
    cut = body[: max_len + 1]
    for sep in ("\n", ". ", "; ", " "):
        pos = cut.rfind(sep)
        if pos > max_len // 2:
            end = pos + (1 if sep.startswith(".") or sep.startswith(";") else 0)
            return body[:end].rstrip(" ,;:") + "…"
    return body[:max_len].rstrip(" ,;:") + "…"


def search_docs(question: str, data_dir: Path, top_k: int = TOP_K) -> dict:
    """Семантический поиск по корпусу: dense retrieval + Qdrant (как в М4)."""
    q = (question or "").strip()
    if not q:
        return {"answer": "", "sources": [], "note": "пустой запрос"}

    ensure_index(data_dir)
    client = _get_client()
    vector = _embed_texts([q])[0]
    hits = client.query_points(collection_name=ALIAS, query=vector, limit=top_k).points

    filtered = [h for h in hits if (h.score or 0) >= MIN_SCORE]
    if not filtered:
        return {
            "answer": "",
            "sources": [],
            "note": "В корпусе нет релевантных фрагментов",
        }

    snippets: list[str] = []
    sources: list[dict] = []
    for h in filtered:
        p = h.payload or {}
        excerpt = _clean_excerpt(str(p.get("text") or ""))
        snippets.append(f"[{p.get('doc_id', '')}] {excerpt}")
        sources.append(
            {
                "doc_id": p.get("doc_id", ""),
                "title": p.get("title", ""),
                "section": p.get("section") or "",
                "excerpt": excerpt,
                "fact": excerpt,
                "score": round(float(h.score or 0), 4),
            }
        )

    return {
        "answer": "\n\n".join(snippets),
        "sources": sources,
        "note": f"семантический поиск · найдено фрагментов: {len(sources)}",
    }
