import hashlib
from dataclasses import dataclass

import tiktoken

from app.ingestion.extractors import MAX_CHUNKS, TextSection

CHUNK_TOKEN_TARGET = 500
CHUNK_TOKEN_OVERLAP = 75


@dataclass(frozen=True)
class DocumentChunk:
    index: int
    content: str
    metadata: dict[str, str | int]
    content_hash: str


def chunk_document_sections(sections: list[TextSection]) -> list[DocumentChunk]:
    encoding = tiktoken.get_encoding("cl100k_base")
    chunks: list[DocumentChunk] = []

    for section in sections:
        tokens = encoding.encode(section.text, disallowed_special=())
        if not tokens:
            continue
        start = 0
        while start < len(tokens):
            end = min(start + CHUNK_TOKEN_TARGET, len(tokens))
            content = encoding.decode(tokens[start:end]).strip()
            if content:
                metadata = {
                    **section.metadata,
                    "token_start": start,
                    "token_end": end,
                    "tokenizer": "cl100k_base",
                }
                content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
                chunks.append(
                    DocumentChunk(
                        index=len(chunks),
                        content=content,
                        metadata=metadata,
                        content_hash=content_hash,
                    )
                )
                if len(chunks) > MAX_CHUNKS:
                    raise ValueError("The document exceeds the 2,000 chunk indexing limit.")
            if end == len(tokens):
                break
            start = end - CHUNK_TOKEN_OVERLAP

    return chunks
