"""Detached runner for one persistent Claude conversation."""
import argparse
from store import Store
from reminder_core.autocontinue import AutoContinue, run_loop

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task_id")
    args = parser.parse_args()
    run_loop(AutoContinue(Store()), args.task_id)
