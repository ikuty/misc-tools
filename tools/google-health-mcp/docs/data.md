# データ

## 取得元

[Google Health API](https://developers.google.com/health)（`https://health.googleapis.com/v4`）を使います。
旧 Fitbit Web API の後継です。Health Connect のデータは、Google Health アプリに同期された分を取得できます。

## 収集対象

| 内容 | データ型 | 保存する細かさ | スコープ（`.../auth/googlehealth.` に続く部分） |
|---|---|---|---|
| 歩数・移動距離・消費カロリー | `steps` `distance` `total-calories` | 1時間・日 | `activity_and_fitness.readonly` |
| 活動による消費カロリー・階数 | `active-energy-burned` `floors` | 1時間・日 | `activity_and_fitness.readonly` |
| 活動時間・アクティブゾーン・心拍ゾーン別の時間 | `active-minutes` `active-zone-minutes` `time-in-heart-rate-zone` | 1時間・日 | `activity_and_fitness.readonly` |
| 活動レベル・座っていた時間・水泳のラップ・高度 | `activity-level` `sedentary-period` `swim-lengths-data` `altitude` | 1時間・日 | `activity_and_fitness.readonly` |
| 運動の記録 | `exercise` | 1回ごと | `activity_and_fitness.readonly` |
| 心拍数 | `heart-rate` | 1時間・日 | `health_metrics_and_measurements.readonly` |
| 安静時心拍数・心拍ゾーン | `daily-resting-heart-rate` `daily-heart-rate-zones` | 日 | `health_metrics_and_measurements.readonly` |
| 心拍変動・血中酸素・呼吸数 | `daily-heart-rate-variability` `daily-oxygen-saturation` `daily-respiratory-rate` | 日 | `health_metrics_and_measurements.readonly` |
| 睡眠中の呼吸数・皮膚温 | `respiratory-rate-sleep-summary` `daily-sleep-temperature-derivations` | 1回ごと・日 | `health_metrics_and_measurements.readonly` |
| 体重・体脂肪率 | `weight` `body-fat` | 記録ごと | `health_metrics_and_measurements.readonly` |
| 睡眠 | `sleep` | 1回ごと | `sleep.readonly` |
| 栄養 | `nutrition-log` | 記録ごと | `nutrition.readonly` |

水分・身長・高頻度の生データ（心拍変動・血中酸素など）は収集しません。VO2 max・深部体温・血糖値はデータがありません。
書き込みスコープは要求しません。

## テーブル

| テーブル | 主キー | 内容 |
|---|---|---|
| `hourly` | `metric`, `start_utc` | 1時間ごとの値。時刻は UTC |
| `daily` | `metric`, `date` | 日ごとの値。日付は現地時間 |
| `records` | `type`, `id` | 1件ごとの記録。`start_utc`・`end_utc`・`local_date` と、API の内容をそのまま入れた `data`（JSON） |
| `sync_state` | `type` | データ型ごとの最後の成功時刻と、直近のエラー |
| `sync_request` | `id` | `sync_now` の依頼と、完了の時刻・成否 |

`records.local_date` は**開始時刻**の現地日付です。日をまたぐ睡眠は、寝た日になります。

## 指標名（`metric`）

| 指標名 | 単位 | テーブル |
|---|---|---|
| `steps`, `floors`, `swim_strokes` | 回・階 | hourly, daily |
| `distance_m`, `altitude_gain_m` | メートル | hourly, daily |
| `total_kcal`, `active_kcal` | kcal | hourly, daily |
| `active_minutes_{light,moderate,vigorous}` | 分 | hourly, daily |
| `active_zone_minutes_{fat_burn,cardio,peak}` | 分 | hourly, daily |
| `activity_level_minutes_{sedentary,lightly_active,moderately_active,very_active}` | 分 | hourly, daily |
| `heart_zone_seconds_{light,moderate,vigorous,peak}`, `sedentary_seconds` | 秒 | hourly, daily |
| `heart_rate_{avg,min,max}` | bpm | hourly, daily |
| `resting_heart_rate`, `heart_zone_{light,moderate,vigorous,peak}_{min,max}_bpm` | bpm | daily |
| `hrv_ms`, `hrv_deep_sleep_rmssd_ms` | ミリ秒 | daily |
| `spo2_{avg,lower,upper}` | % | daily |
| `respiratory_rate` | 回/分 | daily |
| `skin_temperature_c`, `skin_temperature_baseline_c` | ℃ | daily |

## 読むときの注意

- 値がない日は「0」ではなく「データなし」。平均を出すときは、データのある日だけを使い、日数も示す
- 外部の食事記録アプリから届く栄養は、食事ごとのカロリーと、1日の合計（たんぱく質・脂質・炭水化物）が
  別々の記録になる。食品名・食事区分・食べた時刻は入らないことがある
- 利用中の食事記録アプリは、1日の合計を、3食を入力した後にアドバイス画面を開いたときに書き出す
  （アプリの公式 FAQ による）。食事ごとの PFC は取れない

## API の扱いで分かったこと

| 事象 | 対応 |
|---|---|
| 体重・体脂肪は、`list` だと複数の経路から届いた同じ測定が重複する | 統合した結果を返す `reconcile` を使う |
| 栄養は、`reconcile` だと同じ時刻の記録が1件にまとめられて欠ける | `list` を使う |
| 睡眠中の呼吸数は ID が空で返る | 開始時刻を ID にする |
| 活動レベルは集計 API に対応していない | 生の区間を取得して手元で集計する |
| 集計 API は1回の期間が14日（心拍数・総消費カロリー・活動時間）または90日まで | 分割して呼ぶ |
| 絞り込みに使える時刻の項目が型ごとに違う | `sources.py` の `RECORDS` に型ごとに定義する |
