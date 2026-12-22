# MP2 Reflection

## What worked
Splitting documents on paragraph boundaries (`\n\n`) and packing whole paragraphs while tracking heuristic section headers worked well. Preserving natural paragraph breaks kept complete thoughts intact instead of cutting mid-sentence, and flushing the accumulated buffer whenever a short, punctuation-free header line appeared ensured every chunk stayed strictly aligned with its true `[Source: <title> — <section>]` metadata.

## What didn't work
Using the legacy `qdrant.search()` call and iterating directly over the `QueryResponse` object returned by `qdrant.query_points()` caused runtime errors (`AttributeError: 'QdrantClient' object has no attribute 'search'` and `'tuple' object has no attribute 'payload'`), and leaving `QDRANT_URL` unset triggered a `Connection refused` error until switching to local Qdrant mode. Changing CHUNK_SIZE from 500 characters didn't provide with better score.

## What I'd change
Changed CHUNK_SIZE from 500 to 1000 to get better score. Also used Paragraph chunking instead of fixed size chunking.

## One surprise
I assumed fixed-size character chunking with overlap would outperform simple paragraph packing, so I was surprised by how cleanly splitting on \n\n up to CHUNK_SIZE worked without any overlap at all.
