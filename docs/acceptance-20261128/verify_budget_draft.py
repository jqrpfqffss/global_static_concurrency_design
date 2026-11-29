"""Deliver a real task-detail response while the user is editing a resource budget."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('engine', 'scripts', 'data', 'evidence'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.scripts.resolve(strict=True)))
    from validate_release_workflow import studio

    folder = args.evidence.resolve()
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        folder = Path(tempfile.mkdtemp(prefix='ECRA-accept-', dir=folder))
    with studio(args.engine, args.data, folder) as (url, api), sync_playwright() as pw:
        tasks = api('/tasks')['items']
        assert tasks and all(task['state'] not in ('RUNNING','STOP_REQUESTED') for task in tasks), 'Resource editing requires the previous job to have finished'
        task = tasks[0]
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()
        page.add_init_script("""
            window.qaPendingBudget = [];
            const realFetch = window.fetch.bind(window);
            window.fetch = async (...args) => {
                const url = new URL(args[0]?.url || String(args[0]), location.href);
                const response = await realFetch(...args);
                if (!window.qaBudgetReleased && url.pathname === %s && url.searchParams.has('offset')) {
                    document.documentElement.dataset.qaBudgetResponse = 'received';
                    await new Promise(resolve => window.qaPendingBudget.push(resolve));
                }
                return response;
            };
        """ % json.dumps('/api/tasks/' + task['id']))
        page.goto(url)
        page.get_by_role('link', name='扫描任务', exact=True).click()
        page.locator('html[data-qa-budget-response="received"]').wait_for(state='attached', timeout=60000)
        form = page.locator('.task-controls > details').first
        if not form.evaluate('field => field.open'):
            form.locator('summary').first.click()
        page.get_by_label('资源预设').select_option('manual')
        field = page.get_by_label('进程树峰值提交预算（GiB）')
        field.fill('9')
        field.focus()

        def draft():
            return dict(open=form.evaluate('field => field.open'), can_edit=field.is_visible(), value=field.input_value())

        before = draft()
        page.screenshot(path=folder / '01-editing.png')
        page.evaluate('window.qaBudgetReleased = true; window.qaPendingBudget.splice(0).forEach(resolve => resolve())')
        expect(page.locator('.task-detail > h3')).to_contain_text('预检查' if task['mode'] == 'precheck' else '扫描', timeout=60000)
        after = draft()
        page.screenshot(path=folder / '02-task-loaded.png')
        browser.close()
    record = dict(engine=str(args.engine.resolve()), data=str(args.data.resolve()), task_id=task['id'],
                  before=before, after=after, passed=before == after == dict(open=True, can_edit=True, value='9'))
    (folder / 'receipt.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf8')
    return int(not record['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
