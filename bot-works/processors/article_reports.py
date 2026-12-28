"""Keep small overview counters alongside reports backed by the article ledger."""
from .temporary import split_report


COUNT_FIELDS = ('latest_check', 'problems', 'to_process', 'skipped', 'temporary', 'source')


def article_report(store, slug, config, build):
    # Read the version first. A concurrent inventory, result or ledger change
    # makes these counters ineligible even if this calculation finishes later.
    version = store.get_state(slug + ':report_version')
    retries = {job['title'] for job in store.queue(slug) if job['kind'] == 'article'}
    report = split_report(build(store, slug, config, retries))
    if not retries:
        counts = {field: report[field] for field in COUNT_FIELDS}
        saved = dict(version=version, config=config, counts=counts)
        if store.get_state(slug + ':report_counts') != saved:
            store.set_state(slug + ':report_counts', saved)
    return report


def report_counts(snapshot, slug, config, pending):
    if any(job['kind'] == 'article' for job in pending):
        return None
    saved = snapshot.get_state(slug + ':report_counts')
    if saved and saved['version'] == snapshot.get_state(slug + ':report_version') and saved['config'] == config:
        return dict(saved['counts'], monitor_error=snapshot.get_state(slug + ':monitor_error'))
    return None
