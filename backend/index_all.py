import asyncio
import os

from api.dependencies import get_chunker, get_extractors, get_rag_engine, get_transcriber
from api.document_processor import DocumentProcessor

os.environ['UPLOAD_DIR'] = '/tmp/prof_ai_engineer_uploads'

async def index():
    engine = get_rag_engine()
    await engine.initialize()
    transcriber = get_transcriber()
    extractors = get_extractors(transcriber)
    chunker = get_chunker()
    processor = DocumentProcessor(
        upload_dir='/tmp/prof_ai_engineer_uploads',
        extractors=extractors,
        chunker=chunker,
        transcriber=transcriber
    )

    files = [
        'ch-01-improving-llm-accuracy.md',
        'ch-02-vector-similarity-search-and-hybrid-search.md',
        'ch-03-advanced-vector-retrieval-strategies.md',
        'ch-04-generating-cypher-queries-from-natural-language.md',
        'ch-05-agentic-rag.md',
        'ch-06-constructing-knowledge-graphs-with-llms.md',
        'ch-07-microsofts-graphrag-implementation.md',
        'ch-08-rag-application-evaluation.md',
    ]

    total_chunks = 0
    for fname in files:
        fpath = f'/tmp/prof_ai_engineer_uploads/graphrag/{fname}'
        try:
            chunks = await processor.process_document(fpath, fname)
            await engine.index_chunks(chunks, fname.replace('.md', ''), fname)
            total_chunks += len(chunks)
            print(f'✅ {fname}: {len(chunks)} chunks')
        except Exception as e:
            print(f'❌ {fname}: {e}')
            import traceback
            traceback.print_exc()

    print(f'Total: {total_chunks} chunks')

asyncio.run(index())
