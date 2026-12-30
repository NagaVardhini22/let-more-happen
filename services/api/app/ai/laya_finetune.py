"""
Creator Brahma — Laya Domain Calibration & Fine-Tuning Helper

Uses Laya's built-in `agent.fit(...)` + conformal calibration (vegaml) to train
domain-specific decision heads on your Creator Brahma labeled feedback rows
(saved vs. dismissed topics + published post performance + rubric ratings).

Run inside the `laya` container once you have labeled Creator Brahma rows:
    docker compose exec laya python /app/laya_finetune.py --input /data/brahma_labels.jsonl --output /data/brahma_head
"""

import argparse
import json
from pathlib import Path

CREATOR_BRAHMA_QUESTIONS = {
    "persona_fit": {
        "type": "score",
        "instructions": "Rate how directly this topic fits the creator's approved niche, pillars, and audience.",
        "criteria": [
            "Completely off-topic",
            "Weakly tangential",
            "Moderately relevant",
            "Strong pillar fit",
            "Exact high-value fit",
        ],
    },
    "newness": {
        "type": "score",
        "instructions": "Rate how fresh and differentiated this development is versus older news.",
        "criteria": [
            "Old or reposted",
            "Minor incremental update",
            "Fresh angle",
            "Substantive new development",
            "Major breaking release",
        ],
    },
    "should_cover": {
        "type": "noul",
        "instructions": "Should the creator cover this topic in a short-form video this week?",
    },
}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Fit & calibrate Laya decision heads for Creator Brahma.")
    parser.add_argument("--input", required=True, help="Path to JSONL file of labeled Creator Brahma topics.")
    parser.add_argument("--output", default="/root/.cache/huggingface/brahma_fitted", help="Directory to save fitted heads.")
    parser.add_argument("--target-precision", type=float, default=0.90, help="Target auto-route precision.")
    args = parser.parse_args()

    import laya

    rows = load_jsonl(Path(args.input))
    if len(rows) < 20:
        raise SystemExit(
            f"Need at least 20 labeled rows to fit & calibrate reliably (got {len(rows)}). "
            "Use Creator Brahma's Save/Dismiss buttons and Published Post results to collect labels first."
        )

    agent = laya.Agent(vegaml=True)
    report = agent.fit(
        rows,
        questions=CREATOR_BRAHMA_QUESTIONS,
        calibrate=True,
        target_precision=args.target_precision,
    )
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    if hasattr(agent, "save"):
        agent.save(str(out_dir))
    print(json.dumps({"status": "fitted", "rows": len(rows), "output": str(out_dir), "report": report}, indent=2, default=str))


if __name__ == "__main__":
    main()
