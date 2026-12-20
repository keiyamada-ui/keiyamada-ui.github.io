"""Threads で note（AI の勉強ノート）をゆっくり案内していく（2026-12-20 から）。

Kさんの方針：
- 楽天の PR 投稿は成果が出ていないので、少しずつ減らす（ゼロにはしない）。理由は正直に伝える。
- 急に note の宣伝ばかりにならないよう、最初に「note も書き始めました」と1回お知らせしてから、
  昼の枠（ふだんはつぶやき）の一部を note の紹介にし、その割合を週ごとに少しずつ増やす。

config.yaml の `note:`
  enabled: true / false
  urlname: note のユーザー名（https://note.com/〇〇）
  start: お知らせを出す日。この日から数えて週ごとに紹介を増やし、PR 投稿の間隔を広げる
  announce: お知らせの本文（リンクは自分への返信に付ける）

紹介する記事は note の公開の一覧から、まだ Threads で紹介していない新しい物を選ぶ。
本文は言い回しを入れかえた短い文＋題名、リンクは自分への返信に付ける（PR 投稿と同じ形）。
"""

import datetime
import json
import random
from pathlib import Path

import requests

CONTENTS_API = "https://note.com/api/v2/creators/{name}/contents?kind=note&page=1"
# お知らせの日からの週ごとの、昼の枠を note の紹介にする割合（1週間あたりの日数 / 7）
RAMP = [(0, 2), (1, 3), (2, 4), (4, 5)]
# PR 投稿の間隔（日）を、2週間ごとに1日ずつ広げる（最大）
PR_INTERVAL_MAX = 4
LEADS = [
    "AIの勉強ノート、今日はこれを書きました📝",
    "最近のAIのニュースで、気になったものをまとめました",
    "家のことや仕事に使えそうなAIの話、noteに書いています",
    "AIに助けてもらいながら勉強中。今日のnoteです",
    "難しい言葉はなるべく使わずに書いてみました",
]


def settings(config):
    note = config.get("note") or {}
    if not note.get("enabled") or not note.get("urlname") or not note.get("start"):
        return None
    start = note["start"]
    start = start if isinstance(start, datetime.date) else datetime.date.fromisoformat(str(start))
    return {**note, "start": start}


def weeks(note, today):
    return (today - note["start"]).days // 7


def is_note_day(config, today):
    """今日の昼の枠を note の紹介にするか（日付から決まる）。お知らせの日は必ず True。"""
    note = settings(config)
    if not note or today < note["start"]:
        return False
    if today == note["start"]:
        return True
    per_week = next(n for w, n in reversed(RAMP) if weeks(note, today) >= w)
    return random.Random(f"kotori-note-{today.isoformat()}").random() < per_week / 7


def pr_interval(config, today):
    """PR 投稿の間隔（日）。note を始めてから2週間ごとに1日ずつ広げる。"""
    base = config["auto_post"]["pr_min_interval_days"]
    note = settings(config)
    if not note or today < note["start"]:
        return base
    return min(max(base, PR_INTERVAL_MAX), base + weeks(note, today) // 2)


def fetch_contents(name, timeout=15):
    res = requests.get(CONTENTS_API.format(name=name), timeout=timeout,
                       headers={"User-Agent": "kotori-autopost/1.0", "Accept": "application/json"})
    res.raise_for_status()
    return (res.json().get("data") or {}).get("contents") or []


def announced(posted):
    return any(p.get("kind") == "note" and p.get("note_key") == "announce" for p in posted)


def prepare(today, config, drafts_dir, posted, fetch=fetch_contents):
    """今日の note の投稿の下書き（drafts/日付-note.json）を作り、(名前, 番号, 理由) を返す。"""
    note = settings(config)
    if not note:
        return None, None, "note の紹介はオフです"
    if not is_note_day(config, today):
        return None, None, "今日は note の紹介の日ではありません"
    name = f"{today.isoformat()}-note.json"
    path = Path(drafts_dir) / name
    if path.exists():
        done = {(p["draft"], p["post_index"]) for p in posted}
        return (name, 0, None) if (name, 0) not in done else (None, None, "今日の note の紹介は出しました")
    profile = f"https://note.com/{note['urlname']}"
    if not announced(posted):
        post = {"type": "note", "note_key": "announce", "text": note.get("announce", "").strip(),
                "reply_text": f"noteはこちらです📝\n{profile}"}
        if not post["text"]:
            return None, None, "お知らせの本文（note.announce）がありません"
    else:
        shown = {p.get("note_key") for p in posted if p.get("kind") == "note"}
        try:
            items = fetch(note["urlname"])
        except Exception as e:  # noqa: BLE001  つながらなければ、ふだんのつぶやきを出す
            return None, None, f"note の記事一覧を読めませんでした（{str(e)[:80]}）"
        fresh = [c for c in items if c.get("key") and c["key"] not in shown and not c.get("price")]
        if not fresh:
            return None, None, "まだ紹介していない note の記事がありません"
        item = fresh[0]
        lead = random.Random(f"kotori-note-lead-{today.isoformat()}").choice(LEADS)
        post = {"type": "note", "note_key": item["key"], "text": f"{lead}\n\n「{item.get('name', '').strip()}」",
                "reply_text": f"続きはnoteで読めます📝\n{profile}/n/{item['key']}"}
    draft = {"date": today.isoformat(), "title": "note の紹介", "kind": "note", "errors": [], "warnings": [],
             "posts": [post]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(draft, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return name, 0, None
