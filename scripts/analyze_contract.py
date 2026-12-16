"""Analyze a contract file (.txt, .pdf, or .docx) from the command line.

    python -m scripts.analyze_contract contract.pdf --types risks summary
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from app.config import get_settings
from app.service.document_parser import DocumentParseError, extract_document
from app.service.engines.registry import EngineRegistry
from app.service.errors import ContractAnalysisError
from app.service.orchestrator import analyze_contract
from app.service.schemas import AnalysisType


async def _run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Analyze a contract file (.txt, .pdf, .docx).")
    parser.add_argument("file", help="Path to a .txt, .pdf, or .docx contract file.")
    parser.add_argument("--id", default=None, help="Contract id (default: file name).")
    parser.add_argument(
        "--types",
        nargs="+",
        choices=[t.value for t in AnalysisType],
        help="Analyses to run (default: all).",
    )
    parser.add_argument("--perspective", help='Assess risk for this party, e.g. "the Client".')
    parser.add_argument(
        "--engine",
        choices=["rules", "gemini", "openai_compat", "hybrid"],
        default=None,
        help="Engine override (default: ANALYZER setting).",
    )
    parser.add_argument("--out", help="Write JSON here instead of stdout.")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()

    try:
        parsed = await asyncio.to_thread(
            extract_document,
            args.file,
            max_pages=settings.max_pdf_pages,
        )
    except (FileNotFoundError, DocumentParseError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    registry = EngineRegistry.from_settings(settings)

    try:
        engine = registry.resolve(args.engine)
        result = await analyze_contract(
            args.id or os.path.basename(args.file),
            parsed.text,
            args.types,
            perspective=args.perspective,
            engine=engine,
            max_input_chars=settings.max_contract_chars,
            page_offsets=parsed.page_offsets or None,
        )
    except ContractAnalysisError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        for name, message in exc.errors_by_analysis.items():
            print(f"  - {name}: {message}", file=sys.stderr)
        return 1
    finally:
        await registry.aclose()

    payload = json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False)
    if args.out:
        await asyncio.to_thread(Path(args.out).write_text, payload, encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run(sys.argv[1:])))
