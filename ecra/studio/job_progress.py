"""Store meaningful archive progress and poll cancellation without multiplying slow writes."""
import threading
import time

from ..operation_progress import OperationCancelled


def archive_progress(store, item, started, stopping_message, cancel_message):
    lock = threading.Lock()
    last_check = last_save = 0
    dirty = False

    def update(changes):
        nonlocal last_check, last_save, dirty
        with lock:
            if store.stopping.is_set():
                raise OperationCancelled(stopping_message)
            previous_stage = item['stage']
            dirty = dirty or any(item.get(k) != v for k, v in changes.items())
            item.update(changes)
            now = time.monotonic()
            if now - last_check < .5 and previous_stage == item['stage']:
                return
            persist = dirty or now - last_save >= 5
            with store.connect() as conn:
                if persist:
                    conn.execute('BEGIN IMMEDIATE')
                current = conn.execute('SELECT state FROM jobs WHERE id=?', (item['id'],)).fetchone()
                if current and current[0] == 'CANCELLING':
                    raise OperationCancelled(cancel_message)
                if persist:
                    item['elapsed_seconds'] = round(now - started, 1)
                    store.save(conn, item)
            # A slow disk may take longer than the entire update interval to commit.
            last_check = time.monotonic()
            if persist:
                last_save = last_check
                dirty = False

    return update
