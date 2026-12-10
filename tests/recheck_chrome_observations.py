"""Record current Chrome observations for the vacancies in a review checklist."""

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

from tests.chrome_observation_deadline import charityjob_closing_time
from tests.refresh_chrome_evidence import read_records, write_records
from tests.test_utils import load_jobs_from_index
from tests.vacancy_links import classify_browser, manual_chrome_record_rejection, probe_browser


def automated_observation(job, page, now, driver_error):
    url = job['apply_url']
    unverified = {
        'url': url,
        'observed_at': now.isoformat(),
        'outcome': 'inconclusive',
        'source': 'automated_chrome',
    }
    if not page:
        return {**unverified, 'detail': driver_error or 'Chrome returned no page'}

    outcome, detail = classify_browser(job, page)
    if outcome != 'browser_open':
        return {**unverified, 'detail': detail}
    if page.get('error'):
        return {**unverified, 'detail': page['error']}
    if urldefrag(page['url']).url != urldefrag(url).url:
        return {**unverified, 'detail': 'Chrome did not stay on the checklist vacancy URL'}
    if urlsplit(url).hostname not in ('www.charityjob.co.uk', 'charityjob.co.uk'):
        return {**unverified, 'detail': 'automatic deadline verification is available for CharityJob adverts'}

    evidence = page.get('vacancy_evidence') or {}
    closes = charityjob_closing_time(evidence.get('text', ''))
    if closes is None:
        return {**unverified, 'detail': 'no unambiguous closing date and time was visible in Chrome'}
    record = {
        'url': url,
        'observed_at': evidence.get('observed_at'),
        'closes_at': closes.astimezone(timezone.utc).isoformat(),
        'employer': evidence.get('employer'),
        'title': evidence.get('title'),
        'application_button': evidence.get('application_button'),
        'outcome': 'live',
        'source': 'automated_chrome',
    }
    rejection = manual_chrome_record_rejection(job, record, now)
    if rejection:
        return {**unverified, 'detail': rejection}
    return record


def recheck_observations(source: Path, output: Path) -> dict:
    """Check current catalog URLs and write live or inconclusive observations."""
    checklist = read_records(source)
    jobs = {job['id']: job for job in load_jobs_from_index()}
    selected = {}
    for job_id, entry in checklist.items():
        job = jobs.get(job_id)
        if not job or not isinstance(entry, dict) or not entry.get('url') or entry['url'] != job['apply_url']:
            raise ValueError(f'The checklist entry for {job_id!r} does not match a current listing URL')
        selected[job_id] = job

    urls = list(dict.fromkeys(job['apply_url'] for job in selected.values()))
    pages, error = probe_browser(urls, regular_chrome=True, capture_evidence=True) if urls else ({}, None)
    now = datetime.now(timezone.utc)
    observations = {
        job_id: automated_observation(job, pages.get(job['apply_url']), now, error)
        for job_id, job in selected.items()
    }
    write_records(output, observations)
    return observations
