"""CLI entry point to execute and print the six-day ledger replay."""

from ledger.replay import format_replay_report, run_assessment_replay


def main() -> None:
    engine, snapshots = run_assessment_replay()
    print(format_replay_report(engine, snapshots))


if __name__ == "__main__":
    main()
