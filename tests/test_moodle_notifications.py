from mcp.server.fastmcp import FastMCP

from technion_mcp import moodle_tools


def note(i, read=False, body="<b>hi</b>"):
    return {"id": i, "subject": f"s{i}", "read": read, "timecreated": 1797956645, "component": "mod_forum",
            "contexturl": f"https://m.x/{i}", "fullmessage": body}


class Fake:
    """Serves a newest-first list in pages, like Moodle, and records the calls."""

    def __init__(self, notes):
        self.notes, self.calls = notes, []

    def call(self, function, **p):
        if function == "core_webservice_get_site_info":
            return {"userid": 7}
        assert function == "message_popup_get_popup_notifications" and p["useridto"] == 7 and p["newestfirst"] == 1
        self.calls.append((p["limit"], p["offset"]))
        return {"notifications": self.notes[p["offset"]:p["offset"] + p["limit"]], "unreadcount": 3}


def run(notes, **args):
    mcp = FastMCP("t")
    moodle_tools.register(mcp)
    fake = Fake(notes)
    token = moodle_tools.current_client.set(fake)
    try:
        return mcp._tool_manager.get_tool("moodle_get_notifications").fn(**args), fake
    finally:
        moodle_tools.current_client.reset(token)


def test_top_k_newest_with_clean_preview():
    out, fake = run([note(i) for i in range(1, 30)], k=3)
    assert [n["id"] for n in out["notifications"]] == [1, 2, 3]
    assert out["unread_count"] == 3
    first = out["notifications"][0]
    assert first["message"] == "hi" and first["time"] == "2026-12-22T16:24+00:00"
    assert first["url"] == "https://m.x/1" and first["read"] is False
    assert len(fake.calls) == 1  # one page was enough


def test_unread_only_pages_past_read_ones():
    notes = [note(i, read=True) for i in range(1, 70)] + [note(100), note(101)]
    out, fake = run(notes, k=5, unread_only=True)
    assert [n["id"] for n in out["notifications"]] == [100, 101]  # fewer than k exist
    assert fake.calls == [(50, 0), (50, 50)]


def test_k_is_clamped_and_long_messages_are_cut():
    out, _ = run([note(i, body="x" * 5000) for i in range(1, 80)], k=1000)
    assert len(out["notifications"]) == 50
    assert len(out["notifications"][0]["message"]) == moodle_tools.MESSAGE_PREVIEW + 1
    out, _ = run([note(1)], k=0)
    assert len(out["notifications"]) == 1


def test_no_notifications():
    out, _ = run([], k=5)
    assert out["notifications"] == []


def test_forum_wrapper_is_stripped_from_the_preview():
    wrapped = "a -> b\nhttps://m.x/d\nTitle\n" + "-" * 40 + "\nShalom,\n\nclass is cancelled\n" + "-" * 40 + "\nunsubscribe: https://m.x/u"
    out, _ = run([note(1, body=wrapped)], k=1)
    assert out["notifications"][0]["message"] == "Shalom,\n\nclass is cancelled"
