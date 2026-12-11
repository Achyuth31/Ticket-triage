"""Compare the configured engine against 20 separate reference tickets."""
import argparse
import csv
import json
import time
from pathlib import Path

from dotenv import load_dotenv

from triage import EngineError, MAX_BATCH, ROUTES, Result, Ticket, classify, demo_result

ROOT = Path(__file__).resolve().parent
FIELDS = ("category", "priority", "sentiment", "team")


def evaluate(path, use_baseline):
    with path.open(encoding="utf-8-sig", newline="") as source:
        dataset = list(csv.DictReader(source))
    if len(dataset) != 20 or len({row["id"] for row in dataset}) != 20:
        raise ValueError("The evaluation file must contain 20 distinct tickets.")
    cases = []
    for row in dataset:
        ticket = Ticket.model_validate({key: row[key] for key in ("id", "subject", "body")})
        expected = {field: row[field] for field in FIELDS if field != "team"}
        expected["team"] = ROUTES[expected["category"]]
        Result.model_validate({**expected, "reply": "Reference label check."})
        cases.append((ticket, expected))

    scores = dict.fromkeys((*FIELDS, "all_fields"), 0)
    records = []
    for start in range(0, len(cases), MAX_BATCH):
        group = cases[start:start + MAX_BATCH]
        tickets = [ticket for ticket, _ in group]
        if use_baseline:
            predictions = [demo_result(ticket) for ticket in tickets]
            engine = "offline rules baseline"
        else:
            predictions, engine = classify(tickets, require_llm=True)
        for (ticket, expected), prediction in zip(group, predictions, strict=True):
            actual = prediction.model_dump()
            misses = [field for field in FIELDS if expected[field] != actual[field]]
            for field in FIELDS:
                scores[field] += int(field not in misses)
            scores["all_fields"] += int(not misses)
            records.append({"id": ticket.id, "expected": expected, "actual": actual, "misses": misses})
        if not use_baseline and start + MAX_BATCH < len(cases):
            time.sleep(2)
    return engine, scores, records


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="Evaluate the offline rules instead of Gemini.")
    parser.add_argument("--labels", type=Path, default=ROOT / "data" / "evaluation.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation-results.json")
    args = parser.parse_args()
    try:
        engine, scores, records = evaluate(args.labels, args.baseline)
    except (EngineError, ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Evaluation incomplete. {error}\n")

    print(f"Engine: {engine} | Cases: {len(records)}")
    for field, count in scores.items():
        print(f"{field:>12}: {count}/{len(records)} ({count / len(records):.0%})")
    for record in records:
        for field in record["misses"]:
            print(f"{record['id']} {field}: expected {record['expected'][field]!r}; got {record['actual'][field]!r}")
    args.output.write_text(
        json.dumps({"engine": engine, "total": len(records), "correct": scores, "tickets": records},
                   indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    print(f"Details and draft replies: {args.output}")


if __name__ == "__main__":
    main()

