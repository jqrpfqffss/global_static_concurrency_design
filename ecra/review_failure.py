"""Compact terminal failures. The dispatch and the failure share one SQLite ledger."""
from datetime import datetime
import hashlib
import json
import re


VERSION = 2
COUNTS = ('attempt_count', 'format_fix_count', 'summary_fix_count', 'language_fix_count')
CHALLENGES = ('stale_writeback_challenge_count', 'nvic_fact_challenge_count', 'rmw_fact_challenge_count',
              'source_citation_challenge_count')
FIELDS = {'receipt_version', 'finding_id', 'state', 'review_state', 'status', 'review_status',
          'static_classification', 'scan_fingerprint', 'review_request', 'review_base_sequence',
          'failure_stage', 'error_type', 'error', 'last_attempt_time', 'total_attempt_count',
          'previous_done_sha256', *COUNTS, *CHALLENGES}


def compact(row):
    return row.get('receipt_version') == VERSION and row.get('state') == 'TECH_FAILED'


def failure_receipt(result, request):
    from .review_integrity import set_review_state
    row = {key: result[key] for key in ('finding_id', 'static_classification', 'scan_fingerprint',
           'failure_stage', 'error_type', 'last_attempt_time', *COUNTS) if key in result}
    row.update({key: result[key] for key in CHALLENGES if result.get(key)})
    message = ' '.join(result['error'].split()) or row['error_type']
    row.update(receipt_version=VERSION, review_request=request,
               error=message if len(message) <= 1024 else message[:1023]+'…')
    row['attempt_count'] = len(result['attempts']) - result['attempt_start']
    if result['attempt_count'] != row['attempt_count']:
        row['total_attempt_count'] = result['attempt_count']
    return set_review_state(row, 'TECH_FAILED')


def validate_failure(row):
    if (not compact(row) or set(row) - FIELDS or row.get('review_state') != 'TECH_FAILED'
            or row.get('status') is not None or row.get('review_status') is not None
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in
                       ('finding_id', 'scan_fingerprint', 'failure_stage', 'error_type', 'error'))
            or len(row['error']) > 1024 or not re.fullmatch('[a-f0-9]{32}', row.get('review_request', ''))
            or type(row.get('attempt_count')) is not int
            or any(type(row[k]) is not int or row[k] < 0 for k in (*COUNTS, *CHALLENGES, 'total_attempt_count') if k in row)
            or row.get('total_attempt_count', row['attempt_count']) < row['attempt_count']
            or ('previous_done_sha256' in row and not re.fullmatch('[a-f0-9]{64}', row['previous_done_sha256']))):
        raise ValueError('技术失败收据的身份、终态或失败诊断无效')
    if datetime.fromisoformat(row.get('last_attempt_time', '')).utcoffset() is None:
        raise ValueError('技术失败时间缺少时区')


def validate_dispatch(conn, row, sequence=None):
    """Check the original published PENDING event, including its payload hash."""
    validate_failure(row)
    base = row.get('review_base_sequence')
    if type(base) is not int or base <= 0 or (sequence is not None and base >= sequence):
        raise ValueError('技术失败收据的分发序列无效')
    event = conn.execute("SELECT hash,payload FROM ai_events WHERE sequence=? AND finding_id=? AND state='PENDING'",
                         (base, row['finding_id'])).fetchone()
    if not event or hashlib.sha256(event[1].encode()).hexdigest() != event[0]:
        raise ValueError('技术失败对应的分发事件缺失或损坏')
    pending = json.loads(event[1])
    if pending.get('state') != 'PENDING' or any(pending.get(k) != row.get(k) for k in
            ('finding_id', 'review_request', 'scan_fingerprint', 'static_classification')):
        raise ValueError('技术失败收据与分发的扫描身份不一致')


def published_failure(conn, row, watermark):
    from .scan_persistence import _encode
    hashed, raw = _encode(row)
    event = conn.execute("SELECT sequence,payload FROM ai_events WHERE finding_id=? AND hash=? "
                         "AND state='TECH_FAILED' AND sequence<=? ORDER BY sequence LIMIT 1",
                         (row['finding_id'], hashed, watermark)).fetchone()
    if not event or event[1] != raw:
        raise ValueError('技术失败收据与已发布的 SQLite 事件不一致')
    validate_dispatch(conn, row, event[0])
    return row
