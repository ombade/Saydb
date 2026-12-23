"""Run an eval.

python -m dbsay.evals --dataset pagila --system gold [--subset smoke] [--k 3] [--limit N]
"""

import argparse
import sys

from dbsay.errors import LLMUnavailable
from dbsay.evals.dataset import load_dataset, load_subset
from dbsay.evals.report import to_markdown, write_report
from dbsay.evals.runner import run
from dbsay.evals.systems import SYSTEMS, SystemOptions, load_system
from dbsay.evals.variants import DEFAULT_PREFIX, DEFAULT_SEED


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dbsay.evals", description=__doc__)
    parser.add_argument("--dataset", required=True, help="a folder in evals/datasets")
    parser.add_argument(
        "--system",
        required=True,
        help=f"{', '.join(SYSTEMS)}, or package.module:function returning a LoadedSystem",
    )
    parser.add_argument("--model", help="passed to the system")
    parser.add_argument("--cache", action="store_true", help="let the system reuse LLM replies")
    parser.add_argument("--k", type=int, default=3, help="number of variants (default 3)")
    parser.add_argument(
        "--subset", help="only the questions in evals/datasets/<dataset>/subsets/<name>.txt"
    )
    parser.add_argument("--limit", type=int, metavar="N", help="only the first N questions")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="seed for the variants")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help="schema prefix for the variants")
    arguments = parser.parse_args()
    try:
        dataset = (
            load_subset(arguments.dataset, arguments.subset)
            if arguments.subset
            else load_dataset(arguments.dataset)
        )
        options = SystemOptions(dataset, model=arguments.model, cache=arguments.cache)
        system = load_system(arguments.system, options)
        report = run(
            system.ask,
            dataset,
            arguments.k,
            arguments.limit,
            info=system.info,
            seed=arguments.seed,
            prefix=arguments.prefix,
            subset=arguments.subset,
        )
    except (ValueError, RuntimeError) as error:
        parser.error(str(error))
    except LLMUnavailable as error:
        hint = "With --cache, the next run starts where this one stopped."
        sys.stderr.write(f"Stopped, no score: {error.message}. {error.hint or ''} {hint}\n")
        return 1
    paths = write_report(report)
    sys.stdout.write(to_markdown(report))
    sys.stdout.write("\n" + "\n".join(f"Wrote {path}" for path in paths) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
