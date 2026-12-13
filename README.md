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

## ダウンロード

[Releases](https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand/releases/latest) から入手します。

| ファイル | 内容 | 使う場面 |
|---|---|---|
| `SAM3MagicWand-<版>.zip` | プラグイン + エンジン + セットアップスクリプト一式 | **初めてのインストール(推奨)** |
| `SAM3MagicWand-<版>-krita-plugin.zip` | Krita プラグインのみ | Krita の「ファイルからプラグインをインポート」で入れる / プラグインだけ更新する |
| `SHA256SUMS.txt` | 上記のチェックサム | 改ざん・破損の確認 |

プラグインのみの zip だけでは動きません(推論用のエンジンと Python 環境が別に必要です)。初回は一式の zip を使ってください。

## インストール(Windows)

1. `SAM3MagicWand-<版>.zip` を任意の場所に展開します。
2. チェックポイント `sam3.1_multiplex.pt` を用意します(上の「必要なもの」参照)。
3. 展開したフォルダの **`install_windows.bat` をダブルクリック**します。チェックポイントの場所を指定する場合や
   ダウンロードさせる場合は、コマンドプロンプトから次のように実行します。

   ```bat
   install_windows.bat -Checkpoint D:\path\to\sam3.1_multiplex.pt
   install_windows.bat -Download
   ```

   (PowerShell から直接実行する場合: `powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Checkpoint ...`)

   `-Download` は Hugging Face からダウンロードします(事前に利用規約への同意と `hf auth login` が必要)。
   どちらも付けなかった場合は、後から `%LOCALAPPDATA%\SAM3MagicWand\models\sam3.1_multiplex.pt` に置けば使えます。

   セットアップは次を行います(PyTorch などのダウンロードで数 GB・十数分かかります)。

   1. `%LOCALAPPDATA%\SAM3MagicWand\venv` に Python 3.12 の venv を作り、PyTorch(CUDA 版、既定 `cu128`。
      `-Cuda cu126` などで変更可)、SAM 3(facebookresearch/sam3)、PyTorch の版に合わせた `triton-windows` などと、
      同梱の `engine` をインストール
   2. プラグインを `%APPDATA%\krita\pykrita\` にコピー
   3. チェックポイントを `%LOCALAPPDATA%\SAM3MagicWand\models\` に配置
   4. `python -m sam3_wand_engine --check` で GPU・依存関係・チェックポイントを診断(最後に `READY` と出れば準備完了)

4. Krita で:
   1. **設定 > Krita の設定 > Python プラグインマネージャー** で「SAM3 Magic Wand」を有効にし、Krita を再起動
   2. **設定 > ドッキングパネル > SAM3 マジックワンド** で Docker を表示
   3. Docker の「マジックワンド: オフ」ボタン(またはメニューのアクション)でオン

初回オン時にエンジンが起動し SAM 3.1 を読み込みます(数十秒。キャンバス上に進捗が出ます)。
モデルは Krita を終了するまで GPU に常駐するので、2 回目以降はすぐ使えます。

GPU が無い環境で UI だけ試すには `install_windows.bat -Mock` でインストールし、Docker の「エンジン」欄で
「モデル無しのテストエンジン (色ベース)」をオンにします。

### git clone から入れる場合

```powershell
git clone https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand.git
cd Krita-SAM3-Magic-Wand
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Checkpoint D:\path\to\sam3.1_multiplex.pt
```

### Linux

一式の zip を展開(または git clone)して `scripts/setup_linux.sh --checkpoint /path/to/sam3.1_multiplex.pt` を実行します
(プラグインは `~/.local/share/krita/pykrita/`、venv は `~/.local/share/sam3-magic-wand/`)。

## 更新

- **プラグインだけ更新する**: Krita の **ツール > スクリプト > Import Python Plugin from File…**
  (日本語 UI では同じ位置の「ファイルから Python プラグインをインポート」)で `SAM3MagicWand-<版>-krita-plugin.zip` を選び、
  上書きを確認して Krita を再起動します。または一式の zip を展開して `install_windows.bat -PluginOnly`。
- **エンジンも更新する**: 新しい一式の zip を展開して `install_windows.bat` をもう一度実行します
  (既存の venv とチェックポイントはそのまま使われます)。

## アンインストール

1. Krita の Python プラグインマネージャーで無効にし、Krita を終了
2. `%APPDATA%\krita\pykrita\sam3_magic_wand` フォルダと `sam3_magic_wand.desktop` を削除
3. `%LOCALAPPDATA%\SAM3MagicWand`(venv・チェックポイント・ログ)を削除

## うまく動かないとき

| 症状 | 対処 |
|---|---|
| 「エンジン用の Python が見つかりません」 | セットアップが完了していません。`install_windows.bat` を実行するか、Docker の「エンジン」欄で Python のパスを指定 |
| 「エンジンエラー」 | Docker の「ログを表示」(`%LOCALAPPDATA%\SAM3MagicWand\engine.log`)を確認。`%LOCALAPPDATA%\SAM3MagicWand\venv\Scripts\python.exe -m sam3_wand_engine --check` で診断 |
| チェックポイントが見つからない | `%LOCALAPPDATA%\SAM3MagicWand\models\sam3.1_multiplex.pt` に置くか、Docker の「エンジン」欄で指定 |
| GPU メモリ不足 | Docker の「エンジン」欄で画像の最大辺を下げる / 追加引数に `--max-images 1` |
| 「セグメント中…」のまま進まない | Docker の「エンジン再起動」 |
| プラグインがプラグインマネージャーに出ない | Krita 5.2 以降か確認。`%APPDATA%\krita\pykrita\` に `sam3_magic_wand.desktop` と `sam3_magic_wand` フォルダが並んでいるか確認 |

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
python scripts/build_release.py      # dist/ にリリース用 zip と SHA256SUMS.txt を作成
```

バージョンは `krita/sam3_magic_wand/__init__.py`・`engine/sam3_wand_engine/__init__.py`・`engine/pyproject.toml`
の 3 か所で揃えます(`build_release.py` が不一致を検出します)。

テストは GPU も Krita も不要です。`tests/fake_krita.py`(libkis と同名の API を持つ代替モジュール)と
オフスクリーンの Qt で、実際の Qt イベント → イベントフィルタ → 子プロセスのエンジン(色ベースのモック)→
選択範囲、までを通しで検証します。SAM 3.1 との接着部は偽の `torch` / `sam3` で検証しています。

## ライセンス

MIT(このリポジトリのコード)。SAM 3 / SAM 3.1 のコードとチェックポイント(`sam3.1_multiplex.pt`)は
このリポジトリに含まれず、Meta の SAM License に従います。
