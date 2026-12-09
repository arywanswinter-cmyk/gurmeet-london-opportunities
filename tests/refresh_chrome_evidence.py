"""Record fresh observations made by manually checking vacancy pages in Chrome."""

import argparse
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from tests.test_utils import load_jobs_from_index
from tests.vacancy_links import (
    MANUAL_CHROME_EVIDENCE_PATH,
    evidence_timestamp,
    manual_chrome_record_rejection,
)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate key {key!r}')
        result[key] = value
    return result


def read_records(path):
    try:
        records = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_object)
    except ValueError as error:
        raise ValueError(f'Invalid JSON in {path} ({error})') from error
    if not isinstance(records, dict):
        raise ValueError(f'{path} must contain a JSON object keyed by listing ID')
    return records


def write_records(path, records):
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode='w', encoding='utf-8', newline='\n', dir=path.parent,
            prefix=f'.{path.name}.', suffix='.tmp', delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(records, temporary_file, indent=2, ensure_ascii=False, allow_nan=False)
            temporary_file.write('\n')
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        if path.exists():
            temporary_path.chmod(stat.S_IMODE(path.stat().st_mode))
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def refresh_evidence(source: Path, evidence_path: Path, *, allow_empty: bool = False) -> int:
    """Merge a validated batch and return the number of changed observations."""
    incoming = read_records(source)
    if not incoming:
        if allow_empty:
            return 0
        raise ValueError('The source contains no Chrome observations')
    jobs = {job['id']: job for job in load_jobs_from_index()}
    now = datetime.now(timezone.utc)
    for job_id, record in incoming.items():
        if job_id not in jobs:
            raise ValueError(f'Unknown listing ID {job_id!r}')
        rejection = manual_chrome_record_rejection(jobs[job_id], record, now)
        if rejection:
            raise ValueError(f'Observation for {job_id} rejected because {rejection}')

    lock_path = evidence_path.with_name(f'.{evidence_path.name}.lock')
    try:
        with lock_path.open('x'):
            pass
    except FileExistsError as error:
        raise ValueError(f'The evidence file is locked for a refresh ({lock_path})') from error

    try:
        try:
            records = read_records(evidence_path)
        except FileNotFoundError:
            records = {}
        changed = 0
        for job_id, record in incoming.items():
            if job_id in records:
                previous = records[job_id]
                try:
                    previous_time = evidence_timestamp(previous['observed_at'])
                except (AttributeError, KeyError, TypeError, ValueError) as error:
                    raise ValueError(f'The stored observation for {job_id} has an invalid timestamp') from error
                observed = evidence_timestamp(record['observed_at'])
                if observed < previous_time:
                    raise ValueError(f'Observation for {job_id} is older than the stored observation')
                if observed == previous_time:
                    if record != previous:
                        raise ValueError(f'Conflicting observations for {job_id} share the same timestamp')
                    continue
            records[job_id] = record
            changed += 1
        if changed:
            write_records(evidence_path, records)
        return changed
    finally:
        lock_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Path to a JSON object keyed by listing ID')
    args = parser.parse_args()
    try:
        changed = refresh_evidence(args.source, MANUAL_CHROME_EVIDENCE_PATH)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    noun = 'observation' if changed == 1 else 'observations'
    print(f'Updated {changed} Chrome {noun}.')


if __name__ == '__main__':
    main()
