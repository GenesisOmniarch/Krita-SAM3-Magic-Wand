"""Minimal translation table (English source strings, Japanese UI).

The language follows ``SAM3_WAND_LANG`` if set, otherwise Krita's UI
language (``Krita.instance().readSetting("", "locale", ...)`` is not reliable
across versions, so the Qt/OS locale is used).
"""

from __future__ import annotations

import locale
import os

_JA = {
    # actions / docker
    "SAM3 Magic Wand": "SAM3 マジックワンド",
    "SAM3 Magic Wand (on/off)": "SAM3 マジックワンド (オン/オフ)",
    "Magic wand: ON": "マジックワンド: オン",
    "Magic wand: OFF": "マジックワンド: オフ",
    "Mode": "モード",
    "Object": "オブジェクト",
    "All similar": "類似をすべて",
    "Click selects the object under the cursor": "クリックした物体を選択",
    "Click selects every object similar to the one under the cursor": "クリックした物体と似たものをすべて選択",
    "Sensitivity": "感度",
    "Larger = the selection spreads further (applies to the current object at once)":
        "大きいほど選択が広がる (現在のオブジェクトに即時反映)",
    "Hover preview": "ホバーでプレビュー",
    "Show the object under the cursor before clicking": "クリック前にカーソル下の物体を表示",
    "Sample": "サンプル",
    "All visible layers": "表示中の全レイヤー",
    "Active layer": "アクティブレイヤー",
    "Select by description": "説明で選択",
    "e.g. person, sky, red car (English)": "例: person, sky, red car (英語)",
    "Select": "選択",
    "Replace": "置換",
    "Add": "追加",
    "Subtract": "減算",
    "Intersect": "交差",
    "Min. score": "最小スコア",
    "Objects": "オブジェクト",
    "Undo": "元に戻す",
    "Redo": "やり直す",
    "Delete": "削除",
    "Finish": "確定",
    "Cancel": "キャンセル",
    "Refinement": "仕上げ",
    "Antialiasing": "アンチエイリアス",
    "Grow / shrink": "拡張 / 縮小",
    "Feather": "ぼかし",
    "Fill holes": "穴を埋める",
    "Remove islands smaller than": "小さな島を除去",
    "Edge refine": "エッジ補正",
    "Follow fine edges (hair, fur) of the image": "画像の細かい輪郭 (髪・毛) に合わせる",
    "Engine": "エンジン",
    "Python of the SAM 3.1 environment": "SAM 3.1 環境の Python",
    "(auto)": "(自動)",
    "Checkpoint (sam3.1_multiplex.pt)": "チェックポイント (sam3.1_multiplex.pt)",
    "Max. image side sent to the model": "モデルに送る画像の最大辺",
    "Test engine without a model (colour wand)": "モデル無しのテストエンジン (色ベース)",
    "Restart engine": "エンジン再起動",
    "Show log": "ログを表示",
    "Help": "操作方法",
    # status
    "Engine stopped": "エンジン停止中",
    "Starting engine…": "エンジンを起動中…",
    "Loading SAM 3.1…": "SAM 3.1 を読み込み中…",
    "Ready": "準備完了",
    "Engine error": "エンジンエラー",
    "Segmenting…": "セグメント中…",
    "stuck? Restart the engine in the docker": "止まっている場合はドッカーでエンジンを再起動",
    "Reading image…": "画像を読み込み中…",
    "Open a document first": "先にドキュメントを開いてください",
    "Python for the engine not found. Run scripts/setup_windows.ps1 or set the path under Engine.":
        "エンジン用の Python が見つかりません。scripts/setup_windows.ps1 を実行するか、「エンジン」欄で Python のパスを設定してください。",
    "Nothing found": "見つかりませんでした",
    "objects": "個",
    "px": "px",
    "Help text": (
        "クリック: 物体を選択 (置換)\n"
        "Shift+クリック: 追加 / Alt+クリック: 減算 / Shift+Alt+クリック: 交差\n"
        "右クリック: 直前の物体から除外 / Ctrl+クリック: 直前の物体に含める\n"
        "ドラッグ: 矩形で選択 (修飾キーは同じ) / Ctrl+ドラッグ: 直前の物体の矩形\n"
        "[ ]: 感度 / Backspace: 直前のクリックを取消\n"
        "Ctrl+Z / Ctrl+Shift+Z: 取り消し / やり直し\n"
        "Enter: 確定 / Esc: 開始前の選択範囲に戻す\n"
        "ホイール・中ボタン・Space: 通常どおりキャンバス操作"
    ),
}

_EN_OVERRIDES = {
    "Help text": (
        "Click: select the object (replace)\n"
        "Shift+click: add / Alt+click: subtract / Shift+Alt+click: intersect\n"
        "Right-click: exclude from the last object / Ctrl+click: include in it\n"
        "Drag: select with a box (same modifiers) / Ctrl+drag: box for the last object\n"
        "[ ]: sensitivity / Backspace: undo the last click\n"
        "Ctrl+Z / Ctrl+Shift+Z: undo / redo\n"
        "Enter: finish / Esc: back to the selection before\n"
        "Wheel, middle button, Space: canvas navigation as usual"
    ),
}


def _lang() -> str:
    for var in ("SAM3_WAND_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var)
        if v:
            return v.lower()
    try:
        from .qt_compat import QtCore

        name = QtCore.QLocale().name()
        if name:
            return name.lower()
    except Exception:
        pass
    try:
        loc = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        loc = ""
    return loc.lower()


_TABLE = _JA if _lang().startswith("ja") else _EN_OVERRIDES


def _(s: str) -> str:
    return _TABLE.get(s, s)
