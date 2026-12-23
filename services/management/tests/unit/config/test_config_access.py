"""Keep template research separate from production monitoring."""

from seedrail_management.identity.access_store import DeskIdentity


def test_grant_research_access():
    """Allow independent authoring without exposing production state.

    :returns: None.
    """
    editor = DeskIdentity(principal="alice", rights=frozenset({"config_edit"}))
    assert editor.allows_access("config_view")
    assert not editor.allows_access("view")
    assert not DeskIdentity(principal="ops", rights=frozenset({"view"})).allows_access(
        "config_view"
    )
