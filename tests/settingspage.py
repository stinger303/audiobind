"""P7: render_settings sends one panel and leaves the others as empty placeholders the page script fills on
first switch. A test about what a panel CONTAINS (a field, a hint, a warning) does not care which panel the
page happened to open on, so it asks for the page as it looks once every panel has been opened."""

from audiobind import web


def full_settings(state, tab: str = "") -> str:
    """render_settings(state, tab) with every panel mounted (hidden unless it is the active one), which is
    exactly the page the browser shows after each tab has been visited."""
    page = web.render_settings(state, tab)
    for name, _label in web.SETTINGS_TABS:
        placeholder = (f'<div class="ab-tabpanel" id="ab-tab-{name}" data-tab="{name}" data-lazy="1" hidden>'
                       "</div>")
        if placeholder in page:
            body = web.render_settings_panel(state, name)
            page = page.replace(
                placeholder,
                f'<div class="ab-tabpanel" id="ab-tab-{name}" data-tab="{name}" hidden>{body}</div>')
    return page
