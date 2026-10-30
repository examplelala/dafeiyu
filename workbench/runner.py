"""Compatibility CLI for existing reminder scans; implementation lives in reminder_core."""
import argparse
import json
import sys
from store import BASE, Store
from reminder_core.sources import command, collect
from reminder_core.model_adapter import PLAN_SCHEMA, model_plan, decode_plan
from reminder_core.policy import validate_candidate
from reminder_core.calendar_delivery import create_calendar
from reminder_core.reminder_service import reserve, process_plan, run

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--trigger", default="manual")
    parser.add_argument("--model")
    parser.add_argument("--hours", type=int)
    parser.add_argument("--use-default-model", action="store_true")
    parser.add_argument("--init", action="store_true")
    args = parser.parse_args()
    if args.init:
        store = Store()
        store.import_legacy(BASE)
        snapshot = BASE / "context.md"
        if snapshot.exists():
            store.enrich_legacy_titles(snapshot.read_text(encoding="utf-8-sig"))
        print(json.dumps({"database": str(store.path), "counts": store.summary()}, ensure_ascii=False))
        return 0
    overrides = {}
    if args.model:
        overrides["model"] = args.model
    if args.hours is not None:
        overrides["lookback_hours"] = args.hours
    try:
        code, run_id = run(args.apply, args.trigger, overrides, args.use_default_model)
        print(json.dumps({"run_id": run_id, "exit_code": code}, ensure_ascii=False))
        return code
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
