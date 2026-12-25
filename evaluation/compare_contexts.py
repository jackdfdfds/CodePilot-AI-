"""Run the same offline comparison as the UI, without opening a workspace or contacting a provider."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print exact inputs and metrics in JSON format.")
    args = parser.parse_args()
    os.environ.pop("DEEPSEEK_API_KEY", None)
    from codepilot.comparison import compare

    results = compare()
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, default=lambda obj: obj.model_dump()))
        return
    policy = results[0]["policy"]
    print(
        f"Offline fixture | window {policy.window} | threshold {policy.threshold}% | keep {policy.keep_ratio}%"
    )
    print("Strategy    Rounds    Before    After    Replaced turns")
    for row in results:
        stats = row["context"]
        print(
            f"{row['policy'].strategy:<10} {row['requests']:>7} {stats.before:>9} {stats.after:>8}"
            f" {stats.removed_turns:>17}"
        )
    print("Before/after estimate the final analysis input only. Summary rounds also count toward the budget.")


if __name__ == "__main__":
    main()
