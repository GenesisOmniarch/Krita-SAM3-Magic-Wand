# Krita SAM3 Magic Wand

**[最新リリース](https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand/releases/latest)** · [全リリース](https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand/releases) · [モデルの入手先](https://huggingface.co/facebook/sam3.1)

**SAM 3.1(`sam3.1_multiplex.pt`)で動く、Krita 用の「物体がわかる」マジックワンド**

Krita の自動選択ツール(マジックワンド)と同じように **キャンバスを直接クリックするだけ** で選択範囲を作れます。
ただし色の近さではなく **物体そのもの** を選びます。結果は Krita 本来の選択範囲(蟻の行進)になるので、
塗りつぶし・削除・コピー・Krita の Undo・他の選択ツールとの併用がそのまま使えます。

- 別ウィンドウは出しません。操作はすべてキャンバス上、設定は Krita 本体にドッキングする Docker だけ。
- サーバーは立ち上げません。HTTP もポート待ち受けもありません(下の「仕組み」参照)。

---

## はじめに（Windows）

> **NumPy と SciPy の競合が出た場合（v2.0.1 以前）**
>
> Krita を終了し、[最新リリース](https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand/releases/latest) の一式 ZIP（v2.0.2 以降）を展開して `install_windows.bat` を実行してください。既存の Python 3.12 環境で NumPy 1.26.4 と SciPy 1.15.3 をまとめて入れ直します。モデルの再配置は不要です。プラグインだけの更新では修復できません。
>
> `Found Python 3.13` などと表示された場合は Python 3.12 をインストールし、`%LOCALAPPDATA%\SAM3MagicWand` 内の `venv` だけを `venv-old` など未使用の名前に変更してから、BAT を再実行してください。`models` はそのまま残します。

初回は **プラグインとエンジンの一式 ZIP** と **モデルファイル `sam3.1_multiplex.pt`** の両方が必要です。モデルは ZIP に含まれていません。

動作環境は Krita 5.2 以降（Windows 公式インストーラー版を想定）、NVIDIA GPU（CUDA 12.6 以上）、Krita とは別にインストールした **Python 3.12** です。Python 3.12 は `winget install Python.Python.3.12` で導入できます。

### 1. 一式 ZIP を展開する

[最新リリースの **Assets**](https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand/releases/latest) から `SAM3MagicWand-<版>.zip` をダウンロードし、右クリックして「すべて展開」を選びます。展開先に `install_windows.bat` があることを確認してください。

- **初回インストール**には、プラグインとエンジンが両方入った一式 ZIP（v2.0.2 以降）を使います。
- `-krita-plugin.zip` はプラグインのみの更新用です。`Source code (zip)` は開発用のソースコードです。
- `SHA256SUMS.txt` には配布 ZIP のチェックサムが記載されています。

### 2. モデルをダウンロードして配置する

1. Hugging Face にログインし、[facebook/sam3.1](https://huggingface.co/facebook/sam3.1) で利用条件を確認してアクセスを申請します。
2. アクセスが許可されたら、[ファイル一覧](https://huggingface.co/facebook/sam3.1/tree/main) から **`sam3.1_multiplex.pt`** をダウンロードします。
3. **Win + R** を押し、`%LOCALAPPDATA%` を入力して Enter を押します。開いたフォルダー内に `SAM3MagicWand`、その中に `models` を作ります。すでにあるフォルダーはそのまま使えます。
4. `models` の直下に、ダウンロードしたファイルを名前を変えずに置きます。

**配置後のフルパス**

```text
%LOCALAPPDATA%\SAM3MagicWand\models\sam3.1_multiplex.pt
```

ユーザー名が `sora` の場合の例は `C:\Users\sora\AppData\Local\SAM3MagicWand\models\sam3.1_multiplex.pt` です。ZIP の展開先や Krita の `pykrita` フォルダーにモデルを置く必要はありません。

### 3. セットアップを実行する

Krita を閉じ、手順 1 で展開した **`install_windows.bat` をダブルクリック**します。手順 2 の場所にモデルがあれば引数は不要です。依存ライブラリのダウンロードには数 GB の通信が発生します。

依存関係の検査で `No broken requirements found.` と表示され、最後の診断で `checkpoint` 行にモデルのパスが表示され、**`READY`** と出れば準備完了です。`NOT READY` の場合は `NG` の行を確認してください。

すでにセットアップを済ませ、後からモデルを置いた場合は、コマンドプロンプトで次の診断だけを再実行できます。

```bat
cd /d "%LOCALAPPDATA%\SAM3MagicWand"
venv\Scripts\python.exe -m sam3_wand_engine --check
```

### 4. Krita で有効にして試す

1. Krita を起動し、**設定 → Krita の設定 → Python プラグインマネージャー** で「SAM3 Magic Wand」を有効にして Krita を再起動します。
2. 画像を開き、ツールボックスの選択ツールの末尾にある **SAM3** ボタン（水色の点線枠に黄色い星と白い「3」）を押します。標準のマジックワンドは独立して使えます。
3. 初回はモデルの読み込みに数十秒かかります。画像内の物体をクリックし、輪郭に沿って選択範囲が表示されたら Enter で確定します。
4. ブラシや標準のマジックワンドなど、別のツールを選ぶと SAM3 が解除されます。

設定を変更する場合は **設定 → ドッキングパネル → SAM3 マジックワンド** を開きます。手順 2 の場所にモデルを置いた場合は「エンジン」の「チェックポイント」を空欄のままにします。

### モデルの配置方法を選ぶ（任意）

次のいずれかを選ぶと、手順 2 のフォルダー作成と手動コピーを省けます。

| 目的 | 手順 |
|---|---|
| D ドライブなどに置いたまま使う | `install_windows.bat` を実行します。診断で `checkpoint` だけが `NG` なら手順 4 に進み、SAM3 を選ぶ前に **設定 → ドッキングパネル → SAM3 マジックワンド → エンジン → チェックポイント** に `D:\AI Models\sam3.1_multiplex.pt` のようにファイルまで含めたパスを入力し、Enter を押します。すでに起動中なら「エンジン再起動」を押します。 |
| 既存のモデルを標準の場所にコピーする | 展開先でコマンドプロンプトを開き、`install_windows.bat -Checkpoint "D:\AI Models\sam3.1_multiplex.pt"` を実行します。パスは実際の保存先に置き換えてください。 |
| セットアップ中に自動ダウンロードする | Hugging Face でアクセス許可を取得し、`hf auth login` でログインしてから、展開先で `install_windows.bat -Download` を実行します。 |

### セットアップの詳細

- `%LOCALAPPDATA%\SAM3MagicWand\venv` に Python 仮想環境を作成し、PyTorch（CUDA 版、既定は `cu128`）、SAM 3、`triton-windows`、同梱のエンジンなどをインストールします。CUDA 版は `install_windows.bat -Cuda cu126` などで変更できます。
- プラグインは `%APPDATA%\krita\pykrita\` にコピーされます。
- GPU がない環境で UI を試すには `install_windows.bat -Mock` を実行し、パネルの「エンジン」で「モデル無しのテストエンジン (色ベース)」をオンにします。

### Git からインストールする場合（Windows）

```powershell
git clone https://github.com/GenesisOmniarch/Krita-SAM3-Magic-Wand.git
cd Krita-SAM3-Magic-Wand
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1 -Checkpoint D:\path\to\sam3.1_multiplex.pt
```

## Linux でのインストール

Python 3.12 を用意し、一式 ZIP を展開して次のコマンドを実行します。モデルのパスは実際の保存先に置き換えてください。

```bash
bash scripts/setup_linux.sh --checkpoint "/path/to/sam3.1_multiplex.pt"
```

既定のコピー先は `~/.local/share/sam3-magic-wand/models/sam3.1_multiplex.pt`、仮想環境は `~/.local/share/sam3-magic-wand/venv/`、プラグインは `~/.local/share/krita/pykrita/` です。`XDG_DATA_HOME` を設定している場合は `~/.local/share` の部分がその値に変わります。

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

選択ツールの **SAM3** にカーソルを合わせると「SAM3 マジックワンド」と表示されます。別のツールを選ぶと SAM3 が解除されます。
v2.0.2 から「ツール → スクリプト」のオン・オフメニューとドッキングパネルの切り替えボタンを削除しました。感度などの設定は従来どおりドッキングパネルで変更できます。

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
| 初回クリックで `offload_state_to_cpu` エラー | v2.0.1 で修正済みです。最新の一式 ZIP でエンジンも更新してください。 |
| 「エンジン用の Python が見つかりません」 | セットアップが完了していません。`install_windows.bat` を実行するか、Docker の「エンジン」欄で Python のパスを指定 |
| 「エンジンエラー」 | Docker の「ログを表示」(`%LOCALAPPDATA%\SAM3MagicWand\engine.log`)を確認。手順 3 のコマンドで診断 |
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
python -m pip install -r scripts/sam3-constraints.txt pillow pytest PyQt5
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
