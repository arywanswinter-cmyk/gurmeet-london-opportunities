import json
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from tests.recheck_chrome_observations import recheck_observations
from tests.run_chrome_review import run_review


class TestRecheckChromeObservations(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / 'next-observations.json'
        self.output = self.folder / 'observations.json'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.deadline = (self.now + timedelta(days=2)).replace(second=0)
        self.job = {
            'id': 'test-01',
            'apply_url': 'https://www.charityjob.co.uk/jobs/example-employer/project-officer/41',
            'title': 'Project Officer (HEO)',
            'org': 'Example Employer',
        }
        self.prior = {
            'url': self.job['apply_url'],
            'title': self.job['title'],
            'employer': self.job['org'],
            'observed_at': (self.now - timedelta(hours=1)).isoformat(),
            'closes_at': (self.deadline + timedelta(days=1)).isoformat(),
            'application_button': 'Apply Now',
            'outcome': 'live',
        }
        self.write_source(self.prior)
        catalog = patch('tests.recheck_chrome_observations.load_jobs_from_index', return_value=[self.job])
        catalog.start()
        self.addCleanup(catalog.stop)

    def write_source(self, record):
        self.source.write_text(json.dumps({self.job['id']: record}), encoding='utf-8')

    def page(self, deadline=None, **fields):
        closing = (deadline or self.deadline).astimezone(ZoneInfo('Europe/London'))
        text = f'Project Officer\nClosing date: {closing:%d %B %Y at %H:%M}'
        return {
            'status': 200,
            'url': self.job['apply_url'],
            'title': 'Project Officer | Example Employer | CharityJob',
            'text': text,
            'content_type': 'text/html',
            'error': None,
            'vacancy_evidence': {
                'title': 'Project Officer',
                'employer': self.job['org'],
                'application_button': 'How to apply',
                'text': text,
                'observed_at': self.now.isoformat(),
            },
            **fields,
        }

    def test_uses_current_rendered_observation_without_overwriting_checklist(self):
        original = self.source.read_bytes()
        url = self.job['apply_url']
        with patch('tests.recheck_chrome_observations.probe_browser', return_value=({url: self.page()}, None)) as probe:
            records = recheck_observations(self.source, self.output)

        probe.assert_called_once_with([url], regular_chrome=True, capture_evidence=True)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(json.loads(self.output.read_text()), records)
        observed = records[self.job['id']]
        self.assertEqual(observed['outcome'], 'live')
        self.assertEqual(observed['source'], 'automated_chrome')
        self.assertEqual(observed['title'], 'Project Officer')
        self.assertEqual(observed['application_button'], 'How to apply')
        self.assertEqual(datetime.fromisoformat(observed['observed_at'].replace('Z', '+00:00')), self.now)
        self.assertEqual(datetime.fromisoformat(observed['closes_at'].replace('Z', '+00:00')), self.deadline)

    def test_access_mismatch_missing_controls_and_expired_evidence_stay_inconclusive(self):
        evidence = self.page()['vacancy_evidence']
        url = self.job['apply_url']
        cases = {
            'access': self.page(status=403, title='Access denied'),
            'redirect': self.page(url='https://www.charityjob.co.uk/jobs/another-employer/officer/42'),
            'wrong heading': self.page(vacancy_evidence=dict(evidence, title='Another Officer')),
            'wrong employer': self.page(vacancy_evidence=dict(evidence, employer='Another Employer')),
            'missing button': self.page(vacancy_evidence=dict(evidence, application_button='')),
            'expired': self.page(deadline=self.now - timedelta(days=1)),
            'stale snapshot': self.page(vacancy_evidence=dict(
                evidence, observed_at=(self.now - timedelta(days=2)).isoformat(),
            )),
        }
        for reason, page in cases.items():
            with self.subTest(reason=reason):
                output = self.output.with_name(f'{reason}.json')
                with patch('tests.recheck_chrome_observations.probe_browser', return_value=({url: page}, None)):
                    record = recheck_observations(self.source, output)[self.job['id']]
                self.assertEqual(record['outcome'], 'inconclusive')
                self.assertEqual(record['source'], 'automated_chrome')

    def test_changed_checklist_destination_is_rejected_before_any_navigation(self):
        self.write_source(dict(self.prior, url='https://www.charityjob.co.uk/jobs/old/advert/40'))
        with patch('tests.recheck_chrome_observations.probe_browser') as probe, self.assertRaises(ValueError):
            recheck_observations(self.source, self.output)

        probe.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_combined_workflow_imports_new_inconclusive_observation_before_suite(self):
        original = self.source.read_bytes()
        evidence = self.folder / 'chrome_vacancy_evidence.json'
        evidence.write_text(json.dumps({self.job['id']: self.prior}), encoding='utf-8')
        output_dir = self.folder / 'review'
        url = self.job['apply_url']

        def suite(command, **kwargs):
            imported = json.loads(evidence.read_text())
            self.assertEqual(imported, json.loads((output_dir / 'observations.json').read_text()))
            self.assertEqual(imported[self.job['id']]['outcome'], 'inconclusive')
            report = {'tiers': {'tier_1': {'records': [{'vacancy_link_audit': {'links': [{
                'id': self.job['id'], 'url': url, 'outcome': 'unverified',
            }]}}]}}}
            Path(command[-1]).write_text(json.dumps(report), encoding='utf-8')
            return subprocess.CompletedProcess(command, 2)

        with patch('tests.run_chrome_review.MANUAL_CHROME_EVIDENCE_PATH', evidence), \
             patch('tests.refresh_chrome_evidence.load_jobs_from_index', return_value=[self.job]), \
             patch('tests.generate_chrome_observations.load_jobs_from_index', return_value=[self.job]), \
             patch('tests.recheck_chrome_observations.probe_browser', return_value=({}, 'Chrome blocked')), \
             patch('tests.run_chrome_review.subprocess.run', side_effect=suite) as run_suite:
            self.assertEqual(run_review(self.source, output_dir, recheck_chrome=True), 2)

        run_suite.assert_called_once()
        self.assertEqual(self.source.read_bytes(), original)
        checklist = json.loads((output_dir / 'next-observations.json').read_text())
        self.assertEqual(checklist[self.job['id']]['outcome'], '')


if __name__ == '__main__':
    unittest.main()
