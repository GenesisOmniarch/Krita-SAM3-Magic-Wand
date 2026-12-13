# Krita SAM3 Magic Wand

**SAM 3.1(`sam3.1_multiplex.pt`)で動く、Krita 用の「物体がわかる」マジックワンド**

Krita の自動選択ツール(マジックワンド)と同じように **キャンバスを直接クリックするだけ** で選択範囲を作れます。
ただし色の近さではなく **物体そのもの** を選びます。結果は Krita 本来の選択範囲(蟻の行進)になるので、
塗りつぶし・削除・コピー・Krita の Undo・他の選択ツールとの併用がそのまま使えます。

- 別ウィンドウは出しません。操作はすべてキャンバス上、設定は Krita 本体にドッキングする Docker だけ。
- サーバーは立ち上げません。HTTP もポート待ち受けもありません(下の「仕組み」参照)。

---

## 標準マジックワンドとの違い

| | Krita 標準のマジックワンド | SAM3 Magic Wand |
|---|---|---|
| 選択の基準 | 色の近さ | 物体(意味)単位 — 影・模様・グラデーション・テクスチャでも途切れない |
| クリック前の確認 | なし | **ホバープレビュー**: カーソル下で選ばれる物体を事前に色付き表示 |
| 結果の修正 | やり直すしかない | 右クリックで「ここは除外」、Ctrl+クリックで「ここも含める」。同じ物体をその場で修正 |
| しきい値の変更 | 変更後にクリックし直し | `[` `]` やスライダーで **クリック後に** 広げる / 狭める(即時反映) |
| 範囲指定 | なし | ドラッグで矩形指定(矩形内の物体を選択) |
| まとめて選択 | 「類似色を選択」 | **類似をすべて**: クリックした物体と似た物体を画像中からすべて選択 |
| 言葉で選択 | なし | Docker に `person`、`sky`、`red car` などと入れると該当する物体をすべて選択 |
| 仕上げ | 拡張/縮小・ぼかし・アンチエイリアス | 同左 + 穴埋め・小さな島の除去・**エッジ補正**(髪の毛などの輪郭に追従) |
| 修飾キー | Shift=追加 / Alt=減算 / Shift+Alt=交差 | 同じ |

## 操作方法(ツールがオンのとき)

| 操作 | 動作 |
|---|---|
| クリック | カーソル下の物体を選択(置換) |
| Shift+クリック / Alt+クリック / Shift+Alt+クリック | 物体を追加 / 減算 / 交差 |
| 右クリック | 直前の物体から、クリックした部分を除外 |
| Ctrl+クリック | 直前の物体に、クリックした部分を含める |
| ドラッグ | 矩形で物体を選択(修飾キーは同じ) / Ctrl+ドラッグ: 直前の物体の矩形を指定し直す |
| `[` / `]` | 直前の物体の感度を下げる / 上げる |
| Backspace | 直前のクリックを取り消す |
| Ctrl+Z / Ctrl+Shift+Z | 取り消し / やり直し(確定後は Krita 本体の Undo) |
| Enter | 確定(次のクリックから新しい選択) |
| Esc | 開始前の選択範囲に戻す |
| ホイール・中ボタン・Space+ドラッグ など | Krita の通常のキャンバス操作(横取りしません) |
| ペンタブレット / タッチ | マウスと同じ(ペン先=クリック。右クリックを割り当てたサイドボタン=右クリック) |

クリックしてから Enter / Esc / 次の普通のクリックまでが 1 つの「セッション」で、その間はクリックした
物体を何度でも修正できます。選択範囲は結果が出るたびに Krita の選択範囲へ反映され、Krita の Undo
履歴には標準のマジックワンドと同じく結果ごとに 1 ステップ積まれます。

ツールのオン/オフは **ツール > スクリプト > SAM3 Magic Wand (on/off)** か Docker のボタンで行います
(設定 > Krita の設定 > キーボードショートカット でショートカットを割り当てられます)。
オンにすると Krita 側のアクティブツールは標準のマジックワンドに切り替わり(カーソルもワンド)、
ツールボックスや他のツールのショートカットで別のツールを選ぶと自動でオフになります。

## 必要なもの

- Krita **5.2 以降**(座標変換 API `View.flakeToCanvasTransform()` を使用)。Windows 版の公式インストーラ版で想定。
- NVIDIA GPU(CUDA 12.6 以上)。SAM 3.1 は CUDA 必須です。
- Python **3.12 以上**(エンジン用。Krita 同梱の Python とは別に入れます。例: `winget install Python.Python.3.12`)
- チェックポイント `sam3.1_multiplex.pt`([Hugging Face facebook/sam3.1](https://huggingface.co/facebook/sam3.1) で利用規約に同意して入手)

## インストール(Windows)

```powershell
git clone https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand.git
cd Krita-SAM3-Magic-Wand
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Checkpoint D:\path\to\sam3.1_multiplex.pt
```

`-Checkpoint` の代わりに `-Download` を付けると Hugging Face からダウンロードします(事前に利用規約への同意と
`hf auth login` が必要)。スクリプトは次を行います。

1. `%LOCALAPPDATA%\SAM3MagicWand\venv` に Python 3.12 の venv を作り、PyTorch(CUDA 版、既定 `cu128`)、
   SAM 3(facebookresearch/sam3)、`triton-windows` などと、このリポジトリの `engine` をインストール
2. プラグインを `%APPDATA%\krita\pykrita\` にコピー
3. チェックポイントを `%LOCALAPPDATA%\SAM3MagicWand\models\` に配置
4. `python -m sam3_wand_engine --check` で GPU・依存関係・チェックポイントを診断

その後 Krita で:

1. **設定 > Krita の設定 > Python プラグインマネージャー** で「SAM3 Magic Wand」を有効にし、Krita を再起動
2. **設定 > ドッキングパネル > SAM3 マジックワンド** で Docker を表示
3. Docker の「マジックワンド: オフ」ボタン(またはメニューのアクション)でオン

初回オン時にエンジンが起動し SAM 3.1 を読み込みます(数十秒。キャンバス上に進捗が出ます)。
モデルは Krita を終了するまで GPU に常駐するので、2 回目以降はすぐ使えます。

GPU が無い環境で UI だけ試すには `setup_windows.ps1 -Mock` でインストールし、Docker の「エンジン」欄で
「モデル無しのテストエンジン (色ベース)」をオンにします。

Linux では `scripts/setup_linux.sh` を使います(プラグインは `~/.local/share/krita/pykrita/`)。

## Docker(ツールオプション)

- **モード**: オブジェクト / 類似をすべて
- **感度**: 大きいほど選択が広がる。現在のオブジェクトにも即時反映
- **ホバーでプレビュー**、**サンプル**(表示中の全レイヤー / アクティブレイヤー)
- **説明で選択**: 英語の説明(`person`、`dog`、`red car`…)+ 置換/追加/減算/交差、最小スコア
- **オブジェクト**: セッション中の物体一覧、元に戻す・やり直す・削除・確定・キャンセル
- **仕上げ**: アンチエイリアス、拡張/縮小、ぼかし、穴を埋める、小さな島を除去、エッジ補正
- **エンジン**: Python のパス、チェックポイント、モデルに送る画像の最大辺(既定 4096 px。大きい画像は縮小して
  推論しますが、選択範囲は元の解像度で作ります)、エンジン再起動、ログ表示

## 仕組み

```
Krita (Python プラグイン sam3_magic_wand: PyQt のみ、numpy 不要)
 ├─ アプリ全体のイベントフィルタ: キャンバス上のクリック/ドラッグ/キーだけを横取り
 ├─ キャンバスに重ねた透明オーバーレイ: ホバープレビュー・クリック点・矩形・状態表示
 ├─ Docker: 設定
 └─ 子プロセス  python -m sam3_wand_engine --stdio   (venv の Python 3.12 + PyTorch + SAM 3.1)
      Krita とは stdin/stdout のパイプだけで通信(ソケット・ポートなし)
      Krita が終了すると stdin が閉じ、自動で終了
```

- **なぜ子プロセスか**: Krita 同梱の Python には PyTorch/CUDA を読み込めない(ビルド・DLL・GIL の問題)ため、
  推論は専用の Python で動かします。ただしサーバーではありません。プロセス間通信は親子間の匿名パイプのみで、
  ネットワーク機能は一切使いません(`tests/test_no_server.py` で検査)。ユーザーが起動・停止を意識する必要も
  ありません。
- 選択はオブジェクトごとに推論し、マスクは物体の外接矩形に切り抜いて送るので大きな画像でも軽量です。
  合成(追加/減算/交差)は Krita の `Selection.add/subtract/intersect` で行います。
- クリックの度合い(感度)は SAM のマスクロジットのしきい値です。ロジットをキャッシュしているので、
  感度の変更や Undo/Redo ではモデルを再実行しません。
- 通信プロトコルは [docs/protocol.md](docs/protocol.md) を参照。

## 開発

```bash
pip install numpy scipy pillow pytest PyQt5
python -m pytest -q
```

テストは GPU も Krita も不要です。`tests/fake_krita.py`(libkis と同名の API を持つ代替モジュール)と
オフスクリーンの Qt で、実際の Qt イベント → イベントフィルタ → 子プロセスのエンジン(色ベースのモック)→
選択範囲、までを通しで検証します。SAM 3.1 との接着部は偽の `torch` / `sam3` で検証しています。

## ライセンス

MIT(このリポジトリのコード)。SAM 3 / SAM 3.1 のコードとチェックポイント(`sam3.1_multiplex.pt`)は
このリポジトリに含まれず、Meta の SAM License に従います。
