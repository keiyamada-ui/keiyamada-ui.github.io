import datetime
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import autopost  # noqa: E402
import note_posts  # noqa: E402

START = datetime.date(2026, 12, 22)
ITEMS = [{"key": "nnew", "name": "Claude の新機能", "price": 0}, {"key": "npaid", "name": "有料", "price": 300},
         {"key": "nold", "name": "前の記事", "price": 0}]


def config(enabled=True):
    return {"auto_post": {"enabled": True, "pr_posts_from": datetime.date(2026, 10, 1), "pr_min_interval_days": 2},
            "note": {"enabled": enabled, "urlname": "kp", "start": START, "announce": "お知らせです"}}


def fetch(name):
    assert name == "kp"
    return ITEMS


def test_announce_first_then_articles(tmp_path):
    name, index, reason = note_posts.prepare(START, config(), tmp_path, [], fetch=fetch)
    post = json.loads((tmp_path / name).read_text(encoding="utf-8"))["posts"][index]
    assert post["text"] == "お知らせです" and post["note_key"] == "announce"
    assert post["reply_text"].endswith("https://note.com/kp")
    posted = [{"kind": "note", "note_key": "announce", "draft": name, "post_index": 0}]
    day = next(START + datetime.timedelta(days=d) for d in range(1, 30)
               if note_posts.is_note_day(config(), START + datetime.timedelta(days=d)))
    name2, _, _ = note_posts.prepare(day, config(), tmp_path, posted, fetch=fetch)
    post2 = json.loads((tmp_path / name2).read_text(encoding="utf-8"))["posts"][0]
    assert post2["note_key"] == "nnew" and "「Claude の新機能」" in post2["text"]
    assert post2["reply_text"].endswith("https://note.com/kp/n/nnew")
    posted.append({"kind": "note", "note_key": "nnew", "draft": name2, "post_index": 0})
    # 同じ日にもう一度呼んでも二重に出さない
    assert note_posts.prepare(day, config(), tmp_path, posted, fetch=fetch)[0] is None


def test_off_before_start_and_when_disabled(tmp_path):
    assert note_posts.prepare(START - datetime.timedelta(days=1), config(), tmp_path, [], fetch=fetch)[0] is None
    assert note_posts.prepare(START, config(False), tmp_path, [], fetch=fetch)[0] is None
    assert note_posts.pr_interval(config(), START - datetime.timedelta(days=1)) == 2


def test_ramp_grows_and_pr_interval_widens_but_stays():
    first = sum(note_posts.is_note_day(config(), START + datetime.timedelta(days=d)) for d in range(1, 57))
    later = sum(note_posts.is_note_day(config(), START + datetime.timedelta(days=d)) for d in range(57, 113))
    assert later >= first
    assert note_posts.pr_interval(config(), START) == 2
    assert note_posts.pr_interval(config(), START + datetime.timedelta(days=14)) == 3
    assert note_posts.pr_interval(config(), START + datetime.timedelta(days=200)) == 4


def test_fetch_failure_falls_back_to_casual(tmp_path):
    def broken(name):
        raise OSError("つながらない")
    posted = [{"kind": "note", "note_key": "announce", "draft": "x", "post_index": 0}]
    day = next(START + datetime.timedelta(days=d) for d in range(1, 30)
               if note_posts.is_note_day(config(), START + datetime.timedelta(days=d)))
    name, _, reason = note_posts.prepare(day, config(), tmp_path, posted, fetch=broken)
    assert name is None and "読めませんでした" in reason


def test_autopost_uses_note_on_noon_slot_and_replies_link(tmp_path, monkeypatch):
    monkeypatch.setattr(note_posts, "fetch_contents", fetch)
    name, index, _ = autopost.pick(1, START, config(), tmp_path, [], skipped=set())
    assert name == f"{START.isoformat()}-note.json"

    class Fake:
        def __init__(self):
            self.calls = []

        def post_text(self, text, reply_to=None, topic_tag=None):
            self.calls.append((text, reply_to))
            return f"id{len(self.calls)}"

        def permalink(self, media_id):
            return "https://threads.example/p"
    client = Fake()
    out, ok = autopost.run(1, START, config(), tmp_path, tmp_path / "posted", client=client)
    assert ok and "note の紹介" in out
    assert client.calls[1][1] == "id1" and "https://note.com/kp" in client.calls[1][0]
    entry = json.loads((tmp_path / "posted" / f"{START.isoformat()}.json").read_text(encoding="utf-8"))[0]
    assert entry["note_key"] == "announce" and entry["kind"] == "note"
