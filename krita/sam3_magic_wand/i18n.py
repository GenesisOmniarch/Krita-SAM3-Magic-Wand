"""Minimal translation table (English source strings, Japanese UI)."""

from __future__ import annotations

import locale
import os

_JA = {
    "SAM3 Magic Wand": "SAM3 マジックワンド",
    "SAM3 Magic Wand…": "SAM3 マジックワンド…",
    "Select by Description…": "説明で選択…",
    "Refine Selection to Object": "選択範囲をオブジェクトに補正",
    "Select from Path Points": "パスの点から選択",
    "Object-aware magic wand powered by SAM 3.1": "SAM 3.1 によるオブジェクト認識マジックワンド",
    "Click: add point · Right/Alt-click: exclude · Shift: new (add) · Ctrl: new (subtract) · Drag: box":
        "クリック: 点を追加 · 右/Alt+クリック: 除外 · Shift: 新規(追加) · Ctrl: 新規(減算) · ドラッグ: 矩形",
    "Objects": "オブジェクト",
    "New object": "新規オブジェクト",
    "Delete": "削除",
    "Undo": "元に戻す",
    "Redo": "やり直す",
    "Clear": "クリア",
    "Operation": "演算",
    "Add": "追加",
    "Subtract": "減算",
    "Intersect": "交差",
    "Replace": "置換",
    "Sensitivity": "感度",
    "Min. score": "最小スコア",
    "Select all": "すべて選択",
    "Find": "検索",
    "e.g. person, red car, sky": "例: person, red car, sky",
    "Tool": "ツール",
    "Object (click / box)": "オブジェクト (クリック/矩形)",
    "Similar (exemplar box)": "類似 (見本の矩形)",
    "Refinement": "仕上げ",
    "Fill holes": "穴を埋める",
    "Remove islands": "小さな島を除去",
    "Grow / shrink": "拡大 / 縮小",
    "Smooth": "滑らかに",
    "Antialiasing": "アンチエイリアス",
    "Edge refine": "エッジ補正",
    "Feather": "ぼかし",
    "px": "px",
    "Apply to GIMP selection": "GIMP の選択範囲への適用",
    "Also save as channel": "チャンネルとしても保存",
    "Sample merged": "結合サンプリング",
    "Cancel": "キャンセル",
    "Apply": "適用",
    "OK": "OK",
    "Fit": "全体表示",
    "Connecting to SAM3 server…": "SAM3 サーバーに接続中…",
    "starting server…": "サーバーを起動中…",
    "loading model…": "モデルを読み込み中…",
    "Uploading image…": "画像を送信中…",
    "Segmenting…": "セグメント中…",
    "Ready": "準備完了",
    "Applying…": "適用中…",
    "Nothing selected": "何も選択されていません",
    "selected": "選択",
    "Server error": "サーバーエラー",
    "No text given": "テキストが指定されていません",
    "The selection is empty": "選択範囲がありません",
    "The active path has no points": "アクティブなパスに点がありません",
    "No active path": "アクティブなパスがありません",
    "Description": "説明",
    "Objects to select, in English (e.g. 'cat', 'person in red')":
        "選択するもの (英語推奨。例: 'cat', 'person in red')",
    "Minimum confidence of an instance": "インスタンスの最小信頼度",
    "How to combine with the current selection": "現在の選択範囲との合成方法",
    "Use all visible layers instead of the active layer": "アクティブなレイヤーではなく表示中の全レイヤーを使用",
    "Selection operation": "選択演算",
    "Show shortcuts": "ショートカット",
    "Click an instance to toggle it": "インスタンスをクリックで切り替え",
    "instances": "インスタンス",
    "Settings": "設定",
    "Server URL": "サーバー URL",
}


def _lang() -> str:
    for var in ("SAM3_WAND_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var)
        if v:
            return v.lower()
    try:
        loc = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        loc = ""
    if not loc and os.name == "nt":
        try:
            import ctypes

            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if lcid & 0xFF == 0x11:  # LANG_JAPANESE
                return "ja"
        except Exception:
            pass
    return loc.lower()


_TABLE = _JA if _lang().startswith("ja") else {}


def _(s: str) -> str:
    return _TABLE.get(s, s)


def translate_progress(msg: str) -> str:
    """Translate a progress message that starts with a known phrase."""
    for key in ("loading model…", "starting server…"):
        if msg.startswith(key):
            return _(key) + msg[len(key):]
    return _(msg)
