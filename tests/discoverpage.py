"""P7: the Discover page is sent as a shell and its search runs in a worker the page script polls.

A test about what a RESULT looks like (a row, a marker, an escaped title) asks for the page as the browser
shows it once the search came back: the shell, with the results panel the job endpoint returned in
#ab-disc-results."""

import time

from audiobind import discover, web

PLACEHOLDER = '<div id="ab-disc-results" aria-busy="true"></div>'


def wait_for(jobs, job, seconds: float = 10.0) -> dict:
    """The job's snapshot once it has left "running" (the worker threads are real)."""
    end = time.monotonic() + seconds
    while True:
        snap = jobs.snapshot(job)
        if snap["state"] != "running":
            return snap
        if time.monotonic() > end:
            raise AssertionError("the search job never finished")
        time.sleep(0.005)


def searched_page(state, title: str = "", author: str = "") -> str:
    """render_discover(state, "search", title, author) with the finished search's results in place."""
    if not (title or author):
        return web.render_discover(state, "search", title, author)  # no query: no search, no placeholder
    jobs = discover.SearchJobs()
    snap = wait_for(jobs, jobs.start(state, title, author))
    shell = web.render_discover(state, "search", title, author)
    assert PLACEHOLDER in shell, "the page is not a search shell"
    results = web._discover_results(snap["result"])
    return shell.replace(PLACEHOLDER, '<div id="ab-disc-results">' + results + "</div>")
