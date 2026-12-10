"""Import Chrome observations, run the full suite, and write the next checklist."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from typing import Optional

from tests.generate_chrome_observations import generate_template
from tests.recheck_chrome_observations import recheck_observations
from tests.refresh_chrome_evidence import MANUAL_CHROME_EVIDENCE_PATH, refresh_evidence


def run_review(source: Path, output_dir: Optional[Path] = None, *, recheck_chrome: bool = False) -> int:
    """Run the Chrome review workflow and return the suite's exit code."""
    if output_dir is None:
        output_dir = Path(mkdtemp(prefix='chrome-review-', dir=Path.cwd()))
    else:
        output_dir.mkdir()

    try:
        if recheck_chrome:
            observations_path = output_dir / 'observations.json'
            observations = recheck_observations(source, observations_path)
            live = sum(row['outcome'] == 'live' for row in observations.values())
            print(f'Chrome recheck recorded {live} live and {len(observations) - live} inconclusive observations.',
                  flush=True)
            source = observations_path
        changed = refresh_evidence(source, MANUAL_CHROME_EVIDENCE_PATH, allow_empty=True)
    except BaseException:
        if not any(output_dir.iterdir()):
            output_dir.rmdir()
        raise
    noun = 'observation' if changed == 1 else 'observations'
    print(f'Updated {changed} Chrome {noun}.', flush=True)

    report = output_dir / 'suite-report.json'
    environment = os.environ.copy()
    environment.pop('SKIP_NETWORK', None)
    result = subprocess.run(
        [sys.executable, '-u', '-m', 'tests.run_tests', '--regular-chrome', '--json-report', str(report)],
        env=environment, check=False,
    )
    if not report.is_file():
        raise ValueError(f'The suite exited with code {result.returncode} without writing {report}')

    checklist = output_dir / 'next-observations.json'
    count = generate_template(report, checklist)
    noun = 'vacancy' if count == 1 else 'vacancies'
    print(f'Wrote {checklist} with {count} {noun} for manual Chrome review.')
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, nargs='?', default=Path('observations.json'),
                        help='Completed observations file (default: observations.json)')
    parser.add_argument('--output-dir', type=Path,
                        help='Create this directory for the report and checklist (default: a new chrome-review directory)')
    parser.add_argument('--recheck-chrome', action='store_true',
                        help='Recheck a checklist in Chrome before importing dated observations')
    args = parser.parse_args()
    try:
        return run_review(args.source, args.output_dir, recheck_chrome=args.recheck_chrome)
    except (OSError, ValueError) as error:
        print(f'Chrome review could not finish. {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
