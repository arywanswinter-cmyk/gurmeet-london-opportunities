import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.refresh_chrome_evidence import refresh_evidence
from tests.vacancy_links import audit_vacancy_links


class TestRefreshChromeEvidence(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / 'observations.json'
        self.evidence = Path(directory.name) / 'chrome_vacancy_evidence.json'
        self.now = datetime.now(timezone.utc)
        self.job = {
            'id': 'test-01',
            'org': 'Example Employer',
            'title': 'Research Officer (HEO)',
            'apply_url': 'https://employer.example/vacancy/41',
        }
        self.other = dict(
            self.job, id='test-02', title='Policy Officer',
            apply_url='https://employer.example/vacancy/42',
        )
        jobs = patch(
            'tests.refresh_chrome_evidence.load_jobs_from_index', return_value=[self.job, self.other],
        )
        jobs.start()
        self.addCleanup(jobs.stop)

    def observation(self, job=None, *, age=timedelta(minutes=10), **fields):
        if job is None:
            job = self.job
        return {
            'url': job['apply_url'],
            'observed_at': (self.now - age).isoformat(),
            'closes_at': (self.now + timedelta(days=2)).isoformat(),
            'employer': job['org'],
            'title': job['title'],
            'application_button': 'Apply Now',
            **fields,
        }

    def write_records(self, path, records):
        path.write_text(json.dumps(records), encoding='utf-8')

    def read_evidence(self):
        return json.loads(self.evidence.read_text(encoding='utf-8'))

    def test_refresh_merges_new_observation_and_preserves_unrelated_records(self):
        old = self.observation(age=timedelta(minutes=20))
        other = self.observation(self.other)
        fresh = self.observation(title='Research Officer')
        self.write_records(self.evidence, {'test-01': old, 'test-02': other})
        self.write_records(self.source, {'test-01': fresh})

        self.assertEqual(refresh_evidence(self.source, self.evidence), 1)
        records = self.read_evidence()
        self.assertEqual(records['test-01']['observed_at'], fresh['observed_at'])
        self.assertEqual(records['test-01']['title'], fresh['title'])
        self.assertEqual(records['test-02'], other)
        refreshed = self.evidence.read_bytes()

        self.assertEqual(refresh_evidence(self.source, self.evidence), 0)
        self.assertEqual(self.evidence.read_bytes(), refreshed)

    def test_invalid_batch_leaves_existing_file_unchanged(self):
        original = self.observation(age=timedelta(minutes=20))
        self.write_records(self.evidence, {'test-01': original})
        saved = self.evidence.read_bytes()
        invalid_records = {
            'mismatched URL': ('test-02', self.observation(self.other, url=self.job['apply_url'])),
            'unknown listing': ('test-99', self.observation(self.other)),
            'stale observation': ('test-02', self.observation(self.other, age=timedelta(days=2))),
            'future observation': ('test-02', self.observation(self.other, age=-timedelta(hours=1))),
            'no time zone': ('test-02', self.observation(self.other, observed_at='2026-12-09T11:00:00')),
            'missing live fields': ('test-02', {'url': self.other['apply_url']}),
        }
        for description, (listing_id, bad) in invalid_records.items():
            with self.subTest(description=description):
                self.write_records(self.source, {'test-01': self.observation(), listing_id: bad})
                with self.assertRaises(ValueError):
                    refresh_evidence(self.source, self.evidence)
                self.assertEqual(self.evidence.read_bytes(), saved)

    def test_older_observations_and_conflicting_same_time_observations_are_rejected(self):
        fresh = self.observation()
        self.write_records(self.evidence, {'test-01': fresh})
        saved = self.evidence.read_bytes()

        for observation in (
            self.observation(age=timedelta(minutes=20)),
            self.observation(application_button='How to apply'),
        ):
            with self.subTest(observation=observation):
                self.write_records(self.source, {'test-01': observation})
                with self.assertRaises(ValueError):
                    refresh_evidence(self.source, self.evidence)
                self.assertEqual(self.evidence.read_bytes(), saved)

    def test_inconclusive_manual_result_replaces_live_record_and_cannot_pass_the_audit(self):
        url = self.job['apply_url']
        live = self.observation(age=timedelta(minutes=20))
        inconclusive = {
            'url': url,
            'observed_at': self.observation()['observed_at'],
            'outcome': 'inconclusive',
        }
        self.write_records(self.evidence, {'test-01': live})
        self.write_records(self.source, {'test-01': inconclusive})
        self.assertEqual(refresh_evidence(self.source, self.evidence), 1)
        self.assertEqual(self.read_evidence()['test-01'], inconclusive)

        with patch('tests.vacancy_links.MANUAL_CHROME_EVIDENCE_PATH', self.evidence), \
             patch('tests.vacancy_links.check_urls_concurrently', return_value={url: (403, url, 'Forbidden')}), \
             patch('tests.vacancy_links.probe_browser', return_value=({}, 'Browser access error')):
            audit = audit_vacancy_links([self.job])

        self.assertEqual(audit['summary']['manual_open'], 0)
        self.assertEqual(audit['links'][0]['outcome'], 'unverified')
        self.assertEqual(audit['links'][0]['manual_chrome']['status'], 'rejected')


if __name__ == '__main__':
    unittest.main()
