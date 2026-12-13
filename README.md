# GIMP SAM3 Magic Wand

**SAM 3.1（`sam3.1_multiplex.pt`）で動く、GIMP 3 用の「物体がわかる」マジックワンド**

標準のファジー選択（マジックワンド）と同じく「クリックするだけ」で選択できますが、
色の近さではなく **物体そのもの** を選択します。さらに、クリックの追加・除外、矩形、
テキスト（「person」「sky」など）での一括選択、エッジ補正などで標準ワンドより
正確・柔軟に選択範囲を作れます。

![ダイアログ](docs/dialog-mock.png)
<sub>※ テスト用モックエンジン（色ベース）での UI 表示例です。実際には SAM 3.1 が物体単位のマスクを返します。</sub>

---

## 標準マジックワンドとの違い

| | 標準マジックワンド | SAM3 Magic Wand |
|---|---|---|
| 選択の基準 | 色の近さ | 物体（意味）単位 — 影・模様・グラデーションでも途切れない |
| 調整 | しきい値 | **感度**スライダー（マスクのロジットしきい値）＋ 除外クリック |
| 修正 | やり直し | 正/負のクリックを追加して**その場で補正**、Undo/Redo |
| 複数物体 | Shift/Ctrl で合成 | Shift=追加 / Ctrl=減算 / Shift+Ctrl=交差（物体ごとに後から編集可） |
| 矩形 | — | ドラッグで矩形プロンプト（ラフに囲むだけ） |
| 一括選択 | 色で選択 | **テキストで選択**（例: `person`, `red car`）・**見本の矩形から類似物体をすべて選択** |
| 仕上げ | 縁を滑らかに / ぼかし | 穴埋め・小島除去・拡大縮小・スムージング・**エッジ補正（ガイデッドフィルタ）**・アンチエイリアス・ぼかし |
| プレビュー | — | 確定前にライブプレビュー（マーチングアンツ風の輪郭） |

## 構成

```
 GIMP 3 (Python plug-in, 標準ライブラリのみ)            ローカル推論サーバー (PyTorch + CUDA)
┌──────────────────────────────────┐   HTTP    ┌─────────────────────────────────────┐
│ Select ▸ SAM3 ▸ SAM3 Magic Wand… │ ───────▶ │ sam3_wand_server                    │
│  ・GTK ダイアログ (クリック/矩形/テキスト)│  127.0.0.1 │  ・sam3.1_multiplex.pt (SAM 3.1)      │
│  ・選択範囲へ適用 (置換/追加/減算/交差) │ ◀─────── │  ・画像埋め込み/ロジットのキャッシュ        │
└──────────────────────────────────┘   マスク   │  ・合成・仕上げ処理 (numpy/scipy)        │
                                               └─────────────────────────────────────┘
```

GIMP 同梱の Python には PyTorch を入れられないため、モデルは別の Python 環境で
サーバーとして動かします。プラグインは必要なときにサーバーを**自動起動**します。
同じ画像は一度送ればキャッシュされ、2 回目以降のクリックはモデルのデコーダだけが走るので高速です。

## 動作要件

- **GIMP 3.0 以降**（Windows / Linux / macOS）
- **NVIDIA GPU（CUDA）** — SAM 3.1 multiplex は CUDA 必須です（VRAM 8 GB 以上推奨）
- Python 3.12 以上（サーバー用。GIMP の Python とは別）
- チェックポイント `sam3.1_multiplex.pt`（Hugging Face [`facebook/sam3.1`](https://huggingface.co/facebook/sam3.1)。利用規約への同意が必要）

GPU のない Mac などでは、GPU のある別マシンでサーバーを動かして接続できます（後述）。

## インストール

### 1. チェックポイントを置く

`sam3.1_multiplex.pt` を `models/` に置きます。

```
GIMP-SAM3-Magic-Wand/
└── models/
    └── sam3.1_multiplex.pt
```

置いていない場合、セットアップスクリプトが Hugging Face からダウンロードを試みます
（事前に huggingface.co で利用規約に同意し、`hf auth login` が必要）。

### 2. セットアップスクリプトを実行

**Windows**（PowerShell）:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_server.ps1
```

**Linux**:

```bash
scripts/setup_server.sh
```

スクリプトは次を行います。

1. `.venv` を作成し、CUDA 版 PyTorch・SAM 3（facebookresearch/sam3）・サーバーをインストール
2. チェックポイントの確認（なければダウンロード）
3. GIMP のプラグインフォルダへプラグインをコピーし、サーバー自動起動の設定を書き込み

CUDA のバージョンは `TORCH_INDEX`（Linux）/ `-TorchIndex`（Windows）で変更できます
（既定は `https://download.pytorch.org/whl/cu128`）。

### 3. GIMP を再起動

メニュー **選択範囲 ▸ SAM3 ▸ SAM3 マジックワンド…**（英語 UI では Select ▸ SAM3 ▸ SAM3 Magic Wand…） が追加されます。
よく使う場合は「編集 ▸ キーボードショートカット」でショートカットを割り当てると便利です。

### 手動インストール

```bash
# サーバー環境（例）
python3.12 -m venv .venv
.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
.venv/bin/pip install "git+https://github.com/facebookresearch/sam3.git"
.venv/bin/pip install einops psutil pycocotools scipy pillow "setuptools<81"
.venv/bin/pip install -e server
# Windows では追加で: pip install triton-windows

# プラグイン
python scripts/install_plugin.py --server-python .venv/bin/python --checkpoint models/sam3.1_multiplex.pt
```

`install_plugin.py --list` で検出された GIMP プロファイルを確認、`--gimp-dir` で指定、`--link` で開発用シンボリックリンク、
`--uninstall` で削除できます。

## 使い方

### SAM3 マジックワンド（対話ダイアログ）

選択したい物体をクリックするだけです。初回はモデルの読み込みに数十秒かかります（ステータスバーに表示）。

| 操作 | 動作 |
|---|---|
| **クリック** | アクティブなオブジェクトに「含める」点を追加（なければ新規作成） |
| **右クリック / Alt+クリック** | 「除外する」点を追加（はみ出した部分を削る） |
| **Shift+クリック** | 新しいオブジェクトを **追加** で作成 |
| **Ctrl+クリック** | 新しいオブジェクトを **減算** で作成 |
| **Shift+Ctrl+クリック** | 新しいオブジェクトを **交差** で作成 |
| **ドラッグ** | 矩形プロンプト（ラフに囲む）。Shift/Ctrl 併用で新規オブジェクト |
| **N / Esc** | 次のクリックで新しいオブジェクトを開始 |
| **Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z)** | 元に戻す / やり直す |
| **Backspace** | アクティブなオブジェクトの最後の点を削除 |
| **Delete** | アクティブなオブジェクトを削除 |
| **ホイール / + / −**, **0** | ズーム, 全体表示 |
| **中ボタンドラッグ / Space+ドラッグ** | スクロール |

右側のパネル:

- **ツール** — 「オブジェクト」（クリック/矩形）と「類似」（見本の矩形）を切り替え。
  「類似」で物体を矩形で囲むと、**画像内の似た物体をすべて**選択します（SAM 3 の見本プロンプト）。
  右ドラッグで負の見本。インスタンスをクリックすると個別に ON/OFF。
- **すべて選択** — テキストを入力して「検索」。`person`, `car`, `sky`, `red apple` など
  （英語の短い名詞句が最も精度が高いです）。最小スコアのスライダーで検出数を調整できます。
- **オブジェクト** — 作成したオブジェクトの一覧。演算（追加/減算/交差）は後から変更可能。
  **感度**: 右へ動かすと範囲が広がり、左で狭まります（標準ワンドのしきい値に相当）。
- **仕上げ**（すべて元画像のピクセル単位）
  - 穴を埋める（面積指定 / 0 で全部）、小さな島を除去
  - 拡大 / 縮小（正確なユークリッド距離）
  - 滑らかに（輪郭のギザギザを除去）
  - **エッジ補正**: 画像のエッジに沿ってマスク境界を合わせるガイデッドフィルタ（髪・毛並みなどの柔らかい境界に有効）
  - アンチエイリアス、ぼかし
- **GIMP の選択範囲への適用** — 置換 / 追加 / 減算 / 交差、チャンネルとしても保存、結合サンプリング（表示中の全レイヤー）

「適用」は GIMP に反映してダイアログを開いたまま、「OK」は反映して閉じます。適用は 1 回の Undo で取り消せます。

### その他のメニュー（スクリプトからも呼べます）

| メニュー | PDB 名 | 内容 |
|---|---|---|
| 説明で選択… | `plug-in-sam3-select-by-description` | テキストに一致する物体をすべて選択 |
| 選択範囲をオブジェクトに補正 | `plug-in-sam3-refine-selection` | 矩形・楕円・自由選択でラフに囲んだ範囲 → 中の物体を正確に選択 |
| パスの点から選択 | `plug-in-sam3-select-from-path` | アクティブなパスのアンカーをクリックとして使用（1 本目のストローク = 含める、2 本目以降 = 除外） |

いずれも引数 `operation`（replace/add/subtract/intersect）と `sample-merged` を持ちます。

## 設定

設定ファイル（インストーラが作成）:

- Windows: `%APPDATA%\sam3-magic-wand\config.json`
- Linux: `~/.config/sam3-magic-wand/config.json`
- macOS: `~/Library/Application Support/sam3-magic-wand/config.json`

```json
{
  "server_url": "http://127.0.0.1:7865",
  "token": "",
  "server_command": ["C:/sam3/.venv/Scripts/python.exe", "-m", "sam3_wand_server",
                     "--checkpoint", "C:/sam3/models/sam3.1_multiplex.pt"],
  "server_cwd": "C:/sam3/server",
  "startup_timeout": 600,
  "preview_max_side": 1280
}
```

- `server_command` が空の場合は自動起動しません（自分で `scripts/start_server.*` を実行）。
- サーバーのログ: 設定フォルダの `server.log`
- 環境変数 `SAM3_WAND_SERVER`, `SAM3_WAND_TOKEN`, `SAM3_WAND_CONFIG`, `SAM3_WAND_LANG`（`ja`/`en`）で上書きできます。

### サーバーのオプション

```
python -m sam3_wand_server --checkpoint models/sam3.1_multiplex.pt [options]
  --host 127.0.0.1 --port 7865
  --max-images 4            メモリに保持する画像数（LRU）
  --max-objects 64          1 画像あたりのオブジェクト数上限
  --concept-threshold 0.3   テキスト検索で返す最低スコア
  --fa3 auto|on|off         FlashAttention 3（インストール済みなら自動で使用）
  --compile                 torch.compile（起動は遅いがクリックが速くなる）
  --token SECRET            X-Auth-Token を必須にする（LAN 公開時は必須）
  --engine mock             モデルなしのテスト用エンジン（色ベース）
```

### 別マシンの GPU を使う

GPU マシンで:

```bash
scripts/start_server.sh --host 0.0.0.0 --token 長いランダム文字列
```

GIMP 側の `config.json` で `server_url` を `http://GPUマシン:7865`、`token` を同じ値にし、`server_command` を `null` にします。
画像は圧縮して送られ、同じ画像の再送はしません。

## トラブルシューティング

- **「cannot reach SAM3 server」** — `server_command` を設定するか、`scripts/start_server.*` を手動で起動してください。
  起動に失敗した場合は `server.log` を確認。
- **「needs an NVIDIA GPU with CUDA」** — PyTorch が CUDA を認識していません。
  `.venv` の Python で `python -c "import torch; print(torch.cuda.is_available())"` を確認し、
  ドライバに合った `--index-url`（cu126 / cu128 など）で PyTorch を入れ直してください。
- **チェックポイントのダウンロードに失敗** — Hugging Face の `facebook/sam3.1` で利用申請・承認後、`hf auth login`。
- **Flatpak 版 GIMP** — サンドボックス外のプログラムを起動できないため、サーバーは手動で起動してください。
- **選択がずれる** — 「結合サンプリング」の ON/OFF とアクティブなレイヤーのオフセットを確認してください
  （OFF の場合はアクティブなレイヤーの画素で判定し、レイヤー位置に合わせて選択範囲を作ります）。

## 開発

```bash
pip install numpy scipy pillow pytest
python -m pytest tests            # サーバー・クライアント・GIMP スタブ・SAM 3.1 グルーのテスト
python -m sam3_wand_server --engine mock   # GPU なしで UI を試す（server/ で実行）
```

- `server/sam3_wand_server/` — 推論サーバー（`engines/sam31.py` が SAM 3.1 multiplex 連携）
- `plugin/sam3-magic-wand/` — GIMP プラグイン（`sam3wand/ui.py` が GTK ダイアログ、`gimp_host.py` が GIMP 入出力）
- `docs/protocol.md` — HTTP API 仕様

### SAM 3.1 の使い方について（実装メモ）

- 公式の `build_sam3_multiplex_video_predictor` / `handle_request` API を使い、静止画を 1 フレームの動画として扱います（image-only モード）。
- クリック/矩形は tracker の点プロンプト（矩形はラベル 2/3 の角点）、テキスト/見本はディテクタのコンセプトプロンプトです。
  コンセプトプロンプトはセッションをリセットするため、画像ごとに 2 つのセッションを持ちます。
- 感度スライダーのためにマスクの**ロジット**が必要なので、tracker の `add_new_points` の戻り値を薄いラッパーで取得しています。
  取得できない場合は公開 API の二値マスクにフォールバックします。
- 同じプロンプトの結果はキャッシュされ、Undo/Redo やスライダー操作ではモデルを再実行しません。
  点の追加は SAM の「補正」として、それ以外の変更（Undo・点の削除）は物体を作り直して順序に依存しない結果にしています。

## ライセンス

このリポジトリのコードは MIT License です。
SAM 3 / SAM 3.1 のコードとチェックポイントは Meta の [SAM License](https://github.com/facebookresearch/sam3/blob/main/LICENSE) に従います。
チェックポイントはこのリポジトリに含まれていません。
