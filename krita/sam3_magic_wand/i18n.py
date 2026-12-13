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
    "Mode": "選択方法",
    "Action": "操作",
    "Reference": "参照",
    "Selection extent": "選択範囲",
    "Adjustments": "調整",
    "Advanced adjustments": "詳細調整",
    "Use selection as boundary": "選択範囲を境界として使用",
    "Color labeled layers": "色ラベルを指定したレイヤー",
    "Color label": "色ラベル",
    "No label": "ラベルなし",
    "Choose a color label": "参照する色ラベルを選択してください",
    "Could not copy layers": "参照用のレイヤーを複製できません",
    "No visible layers match the color labels": "指定した色ラベルの表示レイヤーがありません",
    "Anti-aliasing": "アンチエイリアス",
    "Threshold: ": "しきい値：",
    "Spread: ": "広がり：",
    "Close Gap: ": "隙間を閉じる：",
    "Grow: ": "拡張：",
    "Feather: ": "ぼかし：",
    "Symmetric Difference": "対称差",
    "Symmetric difference": "対称差",
    "Limit to initial selection": "開始範囲内に限定",
    "Similar color": "近似色",
    "Until boundary color": "境界色まで",
    "Boundary color": "境界色",
    "Threshold": "色のしきい値",
    "Close gaps": "隙間を閉じる",
    "Off": "オフ",
    "Stop at dark lines": "暗線で停止",
    "When growing, stop at pixels this dark or darker (1–255)": "選択の拡張を指定した明るさ以下の線で止めます（1〜255）",
    "Spread": "広がり",
    "Lower values make less similar pixels partly selected": "小さくすると色の差が大きい部分ほど選択を弱めます",
    "Contiguous only": "つながった領域のみ",
    "Smooth": "輪郭の平滑化",
    "Max. hole area": "穴の最大面積",
    "All holes": "すべての穴",
    "Preview": "プレビュー",
    "Opacity": "不透明度",
    "Update interval": "更新間隔",
    "Reset": "初期化",
    "Reset selection options without changing the engine": "エンジン設定を残し、選択ツールの設定を初期値に戻します",
    "Object": "オブジェクト",
    "All similar": "類似をすべて",
    "Click selects the object under the cursor": "クリックした物体を選択",
    "Click selects every object similar to the one under the cursor": "クリックした物体と似たものをすべて選択",
    "Sensitivity": "感度",
    "Larger = the selection spreads further (applies to the current object at once)":
        "大きいほど選択が広がる (現在のオブジェクトに即時反映)",
    "Hover preview": "ホバーでプレビュー",
    "Show the object under the cursor before clicking": "クリック前にカーソル下の物体を表示",
    "Sample": "参照",
    "All visible layers": "表示レイヤー",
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
    "Finish": "調整終了",
    "Cancel": "キャンセル",
    "Refinement": "仕上げ",
    "Antialiasing": "アンチエイリアス",
    "Grow / shrink": "拡張 / 縮小",
    "Feather": "ぼかし",
    "Fill holes": "穴を埋める",
    "Remove islands smaller than": "孤立領域を除去",
    "Edge refine": "エッジ補正",
    "Follow fine edges (hair, fur) of the image": "画像の細かい輪郭 (髪・毛) に合わせる",
    "Engine": "エンジン",
    "Test engine": "テスト用エンジン",
    "Checkpoint": "チェックポイント",
    "Max. image side": "画像の最大辺",
    "Shift adds, Alt subtracts, Shift+Alt intersects": "Shift で追加、Alt で減算、Shift+Alt で交差",
    "Clip each result to the selection present at the start": "操作開始時に選択範囲がある場合、その内側だけを対象にします",
    "Python of the SAM 3.1 environment": "Python",
    "(auto)": "(自動)",
    "Checkpoint (sam3.1_multiplex.pt)": "チェックポイント",
    "Max. image side sent to the model": "画像の最大辺",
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
        "左クリックで選択（Enter 不要）\n"
        "Shift+クリック: 追加 / Alt+クリック: 減算 / Shift+Alt+クリック: 交差\n"
        "右クリック: 直前の物体から除外 / Ctrl+クリック: 直前の物体に含める\n"
        "ドラッグ: 矩形で選択 (修飾キーは同じ) / Ctrl+ドラッグ: 直前の物体の矩形\n"
        "[ ]: 感度 / Backspace: 直前のクリックを取消\n"
        "Ctrl+Z / Ctrl+Shift+Z: 取り消し / やり直し\n"
        "Enter で調整を終了（任意） / Esc: 開始前の選択範囲に戻す\n"
        "ホイール・中ボタン・Space: 通常どおりキャンバス操作"
    ),
}

_EN_OVERRIDES = {
    "Help text": (
        "Click: use the current mode and action\n"
        "Shift+click: add / Alt+click: subtract / Shift+Alt+click: intersect\n"
        "Right-click: exclude from the last object / Ctrl+click: include in it\n"
        "Drag: select with a box (same modifiers) / Ctrl+drag: box for the last object\n"
        "[ ]: sensitivity / Backspace: undo the last click\n"
        "Ctrl+Z / Ctrl+Shift+Z: undo / redo\n"
        "Enter: end refinement (optional) / Esc: back to the selection before\n"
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
