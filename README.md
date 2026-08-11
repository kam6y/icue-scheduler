# iCUE Night Light

iCUE には時刻でプロファイル／キャンバスを切り替える機能がない。就寝時間帯だけ RGB を
消灯して、起床時刻に元のライティングへ戻すための Windows 用スクリプト。

iCUE SDK の排他ライティング制御を使うので、**iCUE 側の設定・プロファイル・キャンバスには
一切書き込まない。** 制御を握っている間だけ上書きし、プロセスが終了すると iCUE が元の
キャンバスをそのまま再開する。

## なぜ必要か

iCUE 5 でこれをやる標準的な手段が存在しない。

| 手段 | 可否 |
|---|---|
| iCUE 内蔵のスケジューラ | ない |
| プロファイルのアプリ連携 | **フォーカス中**のウィンドウが条件なので時刻制御には使えない |
| コマンドラインでのプロファイル切替 | 公式手段がない |
| iCUE SDK で外部から消灯 | できる ← これを使う |

## 動作環境

- Windows
- iCUE 5（5.47.101 で確認）
- Python 3.8 以上（3.13 で確認）
- [cuesdk](https://pypi.org/project/cuesdk/) 4.0.84

iCUE 5 は既定で SDK 接続を受け付けるので、iCUE 側の追加設定は不要だった。

## セットアップ

```powershell
git clone https://github.com/kam6y/icue-scheduler.git
cd icue-scheduler
.\install.ps1
.\setup-schedule.ps1 -Start 23:00 -End 07:00
```

`install.ps1` が `venv/` を作って `cuesdk` を入れる。Python が自動検出できない場合は
`-Python "C:\path\to\python.exe"` で指定する。

## 登録されるタスク

| タスク名 | トリガー | 動作 |
|---|---|---|
| `iCUE Night Light` | 毎日 `-Start` の時刻 | 消灯し、`-End` の時刻に自分で終了して復帰 |
| `iCUE Night Light (Logon)` | ログオン 2 分後 | 消灯時間帯の中なら消灯し直す（夜間再起動対策） |

時間帯外に起動された場合は何もせず即終了する。

## 操作

すべてリポジトリ直下で実行する。

時刻を変更する（同名タスクを上書き登録）:

```powershell
.\setup-schedule.ps1 -Start 01:30 -End 09:00
```

今すぐ消灯する / 今すぐ点灯に戻す:

```powershell
Start-ScheduledTask -TaskName "iCUE Night Light"
Stop-ScheduledTask  -TaskName "iCUE Night Light"
```

まるごと解除する:

```powershell
.\setup-schedule.ps1 -Unregister
```

動作確認（時間帯を無視して 10 秒だけ消灯）:

```powershell
.\venv\Scripts\python.exe .\night.py --duration 10
```

ログは `night.log` に出る（起動ごとに上書き）。

## PC 再起動時の挙動

タスク定義は OS 側に永続化されるので、**再起動しても再登録は不要**。

| 再起動したタイミング | 結果 |
|---|---|
| 消灯時間帯の中（深夜など） | ログオンの 2 分後に消灯し直す |
| 消灯時間帯の外（日中など） | ログオン後に起動はするが、時間帯外なので何もせず終了 |
| 消灯開始時刻に PC が落ちていた | 次に起動できた時点で消灯が始まる（`StartWhenAvailable`） |

ログオン後 2 分待つのは iCUE 本体の起動を待つため。ロック画面で放置されている間は
実行されないが、その状態では iCUE もユーザーセッションにいないので制御対象がない。

ログオン時タスクと毎日タスクは別タスクなので、消灯開始時刻の直前にログオンすると
両方が起動しうる。名前付きミューテックス (`Local\iCUE-Night-Light`) で二重起動を
防いでいて、後から来た方は何もせず終了する。

## 実装メモ

iCUE SDK を触っていて詰まった点。

- **セッションはプロセス内で 1 つだけ。** 切断後に `CueSdk()` を作り直して `connect()`
  しても `CE_InvalidOperation` で失敗する。SDK 自体が 1 秒ごとに自動で再接続を試みるので、
  こちらは接続状態を見張り、復帰したら制御を取り直すだけでよい。
- **`CueSdk.disconnect()` は DLL 内でクラッシュする**（`0xC000001D` = 不正命令）ので
  呼んでいない。デバイスごとに `release_control()` してからプロセスを終了すれば、
  iCUE 側は正常に元のライティングへ復帰する。
- `release_control(None)` は「全デバイス」の意味にならない。`c_char_Array_128` を要求
  されるので、制御を取ったデバイス ID を覚えておいて個別に解放する。
- 切断中は `Connecting`/`Timeout` が毎秒飛んでくる。状態が変化したときだけログに残さないと
  一晩でログが数万行になる。
- 5 秒ごとに全デバイスを再列挙して塗り直している。これで夜間に接続された／復帰した
  デバイスも消灯対象になる。

## 検証結果

以下は実機で確認済み。

- 消灯 → 復帰時刻 → 制御解放 → 終了コード 0 の通し動作
- iCUE を強制終了 → 再起動したときの復帰。iCUE 起動から約 7 秒で全デバイスの制御を
  取り直して消灯が再開する
- 多重起動ガード。稼働中に別タスクから起動しても、後発は何もせず終了する

検証に使ったデバイスは `iCUE LINK System Hub`（130 LED）、`VENGEANCE RGB DDR5`（20 LED）、
マザーボード（4 LED）の 3 つ。
