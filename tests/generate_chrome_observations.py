"""Generate a blank manual Chrome observations template from a vacancy suite report."""

import argparse
import json
from pathlib import Path

from tests.refresh_chrome_evidence import unique_object
from tests.test_utils import load_jobs_from_index


MANUAL_REVIEW_OUTCOMES = ('unverified', 'manual_open')
VALID_OUTCOMES = MANUAL_REVIEW_OUTCOMES + ('http_open', 'browser_open', 'broken')


def vacancy_links_from_report(report):
    try:
        records = report['tiers']['tier_1']['records']
    except (KeyError, TypeError):
        records = []
    if not isinstance(records, list):
        raise ValueError('Invalid Tier 1 records in the suite report')
    audits = [record['vacancy_link_audit'] for record in records
              if isinstance(record, dict) and 'vacancy_link_audit' in record]
    if not audits:
        raise ValueError('The report has no vacancy link audit. Run the network-enabled suite with --json-report.')
    if len(audits) != 1 or not isinstance(audits[0], dict) or not isinstance(audits[0].get('links'), list):
        raise ValueError('Invalid vacancy link audit in the suite report')
    return audits[0]['links']


def generate_template(report_path: Path, output_path: Path) -> int:
    """Write a new template and return the number of vacancies it lists."""
    report = json.loads(report_path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)
    links = vacancy_links_from_report(report)
    jobs = {job['id']: job for job in load_jobs_from_index()}
    template = {}
    for link in links:
        if not isinstance(link, dict) or link.get('outcome') not in VALID_OUTCOMES:
            raise ValueError('Invalid vacancy outcome in the suite report')
        if link['outcome'] not in MANUAL_REVIEW_OUTCOMES:
            continue
        job_id = link.get('id')
        if not isinstance(job_id, str) or job_id not in jobs:
            raise ValueError(f'Unknown listing ID {job_id!r} in the suite report')
        if job_id in template:
            raise ValueError(f'Duplicate listing ID {job_id!r} in the suite report')
        job = jobs[job_id]
        if not job.get('apply_url') or link.get('url') != job['apply_url']:
            raise ValueError(f'The report URL for {job_id} differs from the current listing. Rerun the suite.')
        template[job_id] = {
            'url': job['apply_url'],
            'employer': job['org'],
            'title': job['title'],
            'observed_at': '',
            'closes_at': '',
            'application_button': '',
            'outcome': '',
        }

    contents = json.dumps(template, indent=2, ensure_ascii=False) + '\n'
    output = output_path.open('x', encoding='utf-8', newline='\n')
    try:
        with output:
            output.write(contents)
    except BaseException:
        output_path.unlink(missing_ok=True)
        raise
    return len(template)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, help='JSON report from the network-enabled test suite')
    parser.add_argument('--output', type=Path, default=Path('observations.json'),
                        help='Create a new template at this path (default: observations.json)')
    args = parser.parse_args()
    try:
        count = generate_template(args.report, args.output)
    except FileExistsError:
        parser.error(f'{args.output} already exists. Use --output to choose a new file.')
    except (OSError, ValueError) as error:
        parser.error(str(error))
    noun = 'vacancy' if count == 1 else 'vacancies'
    print(f'Wrote {args.output} with {count} {noun} for manual Chrome review.')


if __name__ == '__main__':
    main()
