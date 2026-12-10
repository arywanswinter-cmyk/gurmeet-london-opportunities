import unittest
from datetime import datetime, timezone

from tests.chrome_observation_deadline import charityjob_closing_time


class TestCharityJobClosingTime(unittest.TestCase):
    def test_parses_visible_posting_metadata(self):
        text = 'Posted on: 08 December 2026 Closing date: 04 January 2027 at 23:30 Tags: Mental Health'

        self.assertEqual(charityjob_closing_time(text), datetime(2027, 1, 4, 23, 30, tzinfo=timezone.utc))

    def test_uses_earlier_description_deadline_when_footer_disagrees(self):
        text = '''Closing Date:
5th January 2027 4pm.
Closing date:
4pm 5th January 2027 ECHO is committed to safeguarding.
Posted on: 04 December 2026 Closing date: 05 January 2027 at 17:30 Tags: Social Care'''

        self.assertEqual(charityjob_closing_time(text), datetime(2027, 1, 5, 16, tzinfo=timezone.utc))

    def test_uses_london_summer_time(self):
        closes = charityjob_closing_time('Closing date 5 July 2027 at 16:00')

        self.assertEqual(closes.astimezone(timezone.utc), datetime(2027, 7, 5, 15, tzinfo=timezone.utc))

    def test_requires_each_deadline_label_to_be_unambiguous(self):
        fallback = '\nClosing date: 05 January 2027 at 17:30 Tags: Education'
        for ambiguous in (
            'Closing Date: 5th January 2027',
            'Application deadline: end of the first week of January',
            'Closing date: 29 February 2027 at 16:00',
            'Closing date: 28 March 2027 at 01:30',
            'Closing date: 31 October 2027 at 01:30',
            'Closing date: 5th January 2027 at 24:30',
        ):
            with self.subTest(ambiguous=ambiguous):
                self.assertIsNone(charityjob_closing_time(ambiguous + fallback))

    def test_does_not_use_unlabelled_times_as_deadlines(self):
        self.assertIsNone(charityjob_closing_time('Interviews: 5 January 2027 at 17:30'))
