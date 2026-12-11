"""同じ言い回し・同じ書き出しが続かないようにする（AI っぽさのいちばんの原因が「毎回同じ形」なので）。

毎朝、この1週間に実際に投稿した文章を数えて、何度も使っている言い回しを見つける。
  ・prompts.VARIETY_NOTE … 「今回は使わない言い回し」と「今日の書き出しの形」を AI に渡す
  ・checks.OVERUSED     … 下書きに入っていたら書き直してもらう（書き直しても残るときは、投稿は止めずに要確認にする）
決まった禁止リストではなく、その時々の口ぐせを毎回見つけるので、新しい口ぐせができても防げる。

書き出しの形は、反響から学ぶ（2026-12-11。紹介動画の「伸びた型を増やし、伸びなかった型を減らす」）:
  ・その日に使った形を下書き（JSON の openings）に残す
  ・この60日の反響から形ごとの平均点を出し（opening_ranking）、十分な差があれば
    いちばん伸びなかった形の日を、いちばん伸びた形に置きかえる（7日に1回→2回になる）
  ・投稿が少ないうちや差が小さいうちは、今まで通り順番に回すだけ
"""

import datetime
import json
import re
from collections import Counter
from pathlib import Path

DAYS = 7
MIN_POSTS = 4       # 投稿がこれより少ないうちは、口ぐせを判断しない
MIN_SHARE = 0.3     # この割合以上の投稿に出てくる言い回しを「使いすぎ」とする
MAX_PHRASES = 12

# AI が書いた文章に出やすい決まり文句。2回以上使っていたら使いすぎとみなす
WATCH = ["え、", "二度見", "ってなる", "ってなった", "なんだよね", "正直", "やつ", "地味に", "あるある",
         "ツリーに書いておく", "ツリーにメモ", "見ておきたい", "わかりすぎ", "これ私だけ", "しがち", "のが大事"]
WATCH_MIN = 2

# 書き出しの形。種類ごと・日ごとに順番に変える
OPENINGS = [
    "その場の一コマ（時間・場所・モノで、今まさに起きている場面を短く描く）",
    "心の声（頭の中のひとりごとを、そのまま一言）",
    "読む人への問いかけ（質問から入る）",
    "言いたいことを先に一言で（理由はあとから）",
    "子どものひと言（セリフ）から",
    "よくある失敗の場面から（体験談としてではなく、よくあることとして）",
    "ちょっとした発見や豆知識から（驚きのリアクションは付けない）",
]
SLOTS = {"集客投稿": 0, "役立つ投稿の1本目": 2, "役立つ投稿の2本目": 4, "PR 投稿": 5}

RANK_DAYS = 60       # 書き出しの形の成績を見る期間
MIN_FORM_POSTS = 5   # 1つの形でこれより少ないと、成績を判断しない（少ないと偶然の差を学んでしまう）
MIN_LIFT = 1.3       # いちばん伸びた形が、いちばん伸びなかった形の何倍以上なら入れかえるか
CURRENT = {}         # 今日の書き出しの形（setup で決まる。下書きの JSON に残す）

_JP = re.compile(r"[ぁ-んァ-ヶ一-龠ー]")
_KANA = re.compile(r"[ぁ-ん]")


def recent_texts(today, posted_dir, drafts_dir, days=DAYS):
    """この1週間に投稿した文章（本文とツリーの続き）。1投稿 = 1つの文字列。"""
    texts = []
    since = today - datetime.timedelta(days=days)
    for path in sorted(Path(posted_dir).glob("*.json")):
        try:
            day = datetime.date.fromisoformat(path.stem)
        except ValueError:
            continue
        if not since <= day < today:
            continue
        for entry in json.loads(path.read_text(encoding="utf-8")):
            draft = Path(drafts_dir) / entry.get("draft", "")
            if not entry.get("draft") or not draft.exists():
                continue
            posts = json.loads(draft.read_text(encoding="utf-8")).get("posts", [])
            i = entry.get("post_index", 0)
            if i < len(posts):
                p = posts[i]
                texts.append("\n".join([p.get("text", ""), *(p.get("thread_parts") or [])]))
    return texts


def _grams(text, low=5, high=10):
    text = re.sub(r"\s+", "", text)
    return {text[i:i + n] for n in range(low, high + 1) for i in range(len(text) - n + 1)}


def overused(texts, limit=MAX_PHRASES):
    """何度も使っている言い回しを、よく使う順に返す。"""
    if len(texts) < MIN_POSTS:
        return []
    found = {}
    for word in WATCH:  # 決まり文句: 合計の回数で見る
        n = sum(t.count(word) for t in texts)
        if n >= WATCH_MIN:
            found[word] = n
    # それ以外の口ぐせ: 何本の投稿に出てくるかで見る
    docs = Counter()
    for t in texts:
        docs.update(_grams(t))
    need = max(3, int(len(texts) * MIN_SHARE + 0.999))
    cands = [g for g, n in docs.items() if n >= need and len(_KANA.findall(g)) >= 2 and len(_JP.findall(g)) == len(g)]
    cands.sort(key=lambda g: (-len(g), -docs[g]))
    for g in cands:  # 長い言い回しを優先し、その一部分だけのものは除く
        if any(g in k for k in found):
            continue
        found[g] = docs[g]
    return [w for w, _ in sorted(found.items(), key=lambda x: -x[1])][:limit]


def form_name(opening):
    """書き出しの形の短い名前（「（」の前）。"""
    return opening.split("（", 1)[0]


def rotation(ranking=None):
    """回す順番。伸びた形と伸びなかった形の差がはっきりしていれば、伸びなかった形を伸びた形に置きかえる。"""
    forms = list(OPENINGS)
    ok = [r for r in (ranking or []) if r["count"] >= MIN_FORM_POSTS]
    if len(ok) >= 2:
        best, worst = ok[0], ok[-1]
        if best["form"] != worst["form"] and best["avg"] >= max(worst["avg"], 0.1) * MIN_LIFT:
            full = {form_name(o): o for o in OPENINGS}
            if best["form"] in full and full.get(worst["form"]) in forms:
                forms[forms.index(full[worst["form"]])] = full[best["form"]]
    return forms


def openings(today, ranking=None):
    """今日の書き出しの形（種類ごと）。毎日ずらして、同じ形が続かないようにする。"""
    d = today.toordinal()
    forms = rotation(ranking)
    return {name: forms[(d + k) % len(forms)] for name, k in SLOTS.items()}


def slot_of(posts, index):
    """下書きの index 番目の投稿が、どの枠（SLOTS のキー）か。つぶやきは枠なしで None。"""
    if index >= len(posts):
        return None
    kind = posts[index].get("type")
    if kind == "buzz":
        return "集客投稿"
    if kind == "pr":
        return "PR 投稿"
    if kind == "value":
        n = sum(1 for p in posts[:index] if p.get("type") == "value")
        return "役立つ投稿の1本目" if n == 0 else "役立つ投稿の2本目"
    return None


def opening_ranking(store, drafts_dir, today, days=RANK_DAYS):
    """この days 日の反響から、書き出しの形ごとの平均点を出す（よい順）。

    下書きに openings が残っていればそれを、無ければ（前からの下書き）その日の順番から求める。
    点数は learn.score（読んだ人からの返信だけを数える）。
    """
    import learn  # 循環を避けるため、ここで読む

    scores = {}
    for v in (store or {}).values():
        try:
            day = datetime.date.fromisoformat(v["date"])
        except (KeyError, ValueError):
            continue
        if not (1 <= (today - day).days <= days) or not v.get("metrics"):
            continue
        path = Path(drafts_dir) / v.get("draft", "")
        if not v.get("draft") or not path.exists():
            continue
        draft = json.loads(path.read_text(encoding="utf-8"))
        posts = draft.get("posts", [])
        slot = slot_of(posts, v.get("post_index", 0))
        if not slot:
            continue
        used = (draft.get("openings") or {}).get(slot) or openings(day)[slot]
        post = posts[v.get("post_index", 0)]
        scores.setdefault(form_name(used), []).append(learn.score(learn.real_metrics(v, post)))
    out = [{"form": f, "count": len(xs), "avg": round(sum(xs) / len(xs), 1)} for f, xs in scores.items()]
    return sorted(out, key=lambda r: -r["avg"])


def note(today, phrases, ranking=None):
    lines = ["# 同じ形をくり返さない（いちばん大事。毎回同じ形だと AI が書いたとすぐ分かる）"]
    if phrases:
        lines.append("最近の投稿で何度も使っている言い回し。今回は使わない（言い換えて似た形にするのもやめる）: "
                     + "、".join(f"「{p}」" for p in phrases))
    lines.append("今日の書き出しの形（種類ごとに決めてある。これに合わせる）:")
    lines += [f"- {k}: {v}" for k, v in openings(today, ranking).items()]
    lines.append("- つぶやき: 何本か書くときは、1本ずつ違う形にする")
    lines.append("見本や例として書かれている言い回しは、そのまま使わない。毎回、自分の言葉で書く。")
    return "\n".join(lines)


def setup(today, posted_dir, drafts_dir, store=None):
    """毎朝の文章作りの前に呼ぶ。(AI に渡す注意書き, 使いすぎの言い回し) を返す。

    store（反響の記録）を渡すと、書き出しの形の成績を見て、伸びた形を多めに回す。
    """
    phrases = overused(recent_texts(today, posted_dir, drafts_dir))
    if phrases:
        print("🔁 最近使いすぎの言い回し: " + "、".join(phrases))
    ranking = []
    if store:
        try:
            ranking = opening_ranking(store, drafts_dir, today)
        except Exception as e:  # noqa: BLE001 - 補助なので、失敗しても順番に回すだけ
            print(f"⚠️ 書き出しの形の成績を出せませんでした（順番に回します）: {str(e)[:150]}")
    if rotation(ranking) != OPENINGS:
        print(f"📈 書き出しの形: 「{ranking[0]['form']}」が伸びているので多めに、「{ranking[-1]['form']}」はお休み")
    CURRENT.clear()
    CURRENT.update(openings(today, ranking))
    return note(today, phrases, ranking), phrases
