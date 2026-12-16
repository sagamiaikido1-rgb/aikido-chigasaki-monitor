# 合気道の自動処理を「決まった時刻」に GitHub へ頼むための、自宅パソコン用の小さなスケジューラ
#
# - Windows のタスクスケジューラが10分おき(と起動時)にこのファイルを動かす
# - 下の表を見て、時刻が来た(または電源が切れていて過ぎた)処理があれば、GitHub に「今すぐ実行して」と頼む
#   (管理画面の「今すぐ集計し直す」ボタンと同じ頼み方。GitHub の時刻実行のような何時間もの遅れが出ない)
# - 実際の処理は、これまで通り GitHub 経由で、このパソコンの作業役(actions-runner)が行う
# - GitHub の鍵は Windows の暗号化機能(DPAPI)で保存したものを読む。ログに鍵は出さない
#
# 設置は setup.ps1 で行う。表を変えたときは、このファイルが1時間以内に GitHub の最新に自分で入れ替わる
# (setup.ps1 のやり直しは、鍵を替えるときだけ)。

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo    = 'sagamiaikido1-rgb/aikido-chigasaki-monitor'
$Home_   = Join-Path $env:ProgramData 'AikidoScheduler'
$KeyFile = Join-Path $Home_ 'token.bin'
$State   = Join-Path $Home_ 'state.json'
$LogFile = Join-Path $Home_ 'log.txt'

# ── 処理の表(時刻は日本時間)──────────────────────────────
# Days    : 動かす日(空 = 毎日)
# Times   : 動かす時刻
# CatchUp : 時刻を過ぎていても、何時間以内なら遅れて頼むか(電源が切れていたとき用)
# Inputs  : 時刻実行と同じ動きにするための指定(手動実行の初期値が時刻実行と違うものだけ)
# 上から順に頼む(同じ時刻なら上が先に動く)
$Jobs = @(
  @{ Name='茅ヶ崎 抽選結果まとめ';       Wf='summary.yml';   Days=@(18);        Times=@('07:17'); CatchUp=24*12; Inputs=@{} }
  @{ Name='寒川 抽選結果まとめ';         Wf='samukawa.yml';  Days=@(15);        Times=@('07:17'); CatchUp=24*14; Inputs=@{} }
  @{ Name='平塚 抽選・予約まとめ';       Wf='hiratsuka.yml'; Days=@(2,11);      Times=@('07:17'); CatchUp=24*8;  Inputs=@{} }
  @{ Name='平塚 当選結果(1日)';         Wf='hiratsuka.yml'; Days=@(1);         Times=@('12:17','18:17'); CatchUp=12; Inputs=@{} }
  @{ Name='申込のお知らせ(1日)';        Wf='reminder.yml';  Days=@(1);         Times=@('08:00'); CatchUp=14;    Inputs=@{ force='0' } }
  @{ Name='抽選申込の登録(30分おき)';   Wf='register.yml';  Days=@(1..15 + 28..31); Times=@(0..23 | ForEach-Object { '{0:00}:11' -f $_; '{0:00}:41' -f $_ }); CatchUp=0.5; Inputs=@{} }
  @{ Name='抽選分析';                   Wf='analyze.yml';   Days=@();          Times=@('20:11'); CatchUp=6;     Inputs=@{} }
  @{ Name='申込案(1日)';                 Wf='flow.yml';      Days=@(1);         Times=@('00:05'); CatchUp=14;    Inputs=@{ cmd='plan' } }
  @{ Name='仮の案(18日)';                Wf='flow.yml';      Days=@(18);        Times=@('12:00'); CatchUp=12;    Inputs=@{ cmd='plan' } }
  @{ Name='見込みの確認(毎日18時)';       Wf='flow.yml';      Days=@(2..15);     Times=@('18:00'); CatchUp=3;     Inputs=@{ cmd='check' } }
  @{ Name='見込みの確認(15日 9・15時)';   Wf='flow.yml';      Days=@(15);        Times=@('09:00','15:00'); CatchUp=1; Inputs=@{ cmd='check' } }
  @{ Name='未承認分の自動登録(15日21時)'; Wf='flow.yml';      Days=@(15);        Times=@('21:00'); CatchUp=1;     Inputs=@{ cmd='auto21' } }
  @{ Name='締切前の自動追加(15日 他団体が増えた日を9件まで)'; Wf='flow.yml'; Days=@(15); Times=@('21:30','22:30','23:10'); CatchUp=0.4; Inputs=@{ cmd='final' } }
  @{ Name='平塚 確定の確認(1時間おき)'; Wf='hiratsuka_flow.yml'; Days=@(1..31); Times=@('06:26','07:26','08:26','09:26','10:26','11:26','12:26','13:26','14:26','15:26','16:26','17:26','18:26','19:26','20:26','21:26','22:26'); CatchUp=0.4; Inputs=@{ flow='register' } }
  @{ Name='平塚 申込状況(毎日)';       Wf='hiratsuka_flow.yml'; Days=@(1..31); Times=@('20:40'); CatchUp=2;   Inputs=@{ flow='check' } }
  @{ Name='平塚 最後の確認(月末)';     Wf='hiratsuka_flow.yml'; Days=@(22..31); Times=@('21:30','22:30'); CatchUp=0.3; Inputs=@{ flow='final' } }
  @{ Name='平塚 次の案(25日)';         Wf='hiratsuka_flow.yml'; Days=@(25);   Times=@('20:50'); CatchUp=2;   Inputs=@{ flow='check'; next='1' } }
  @{ Name='寒川 申込案(25日)';         Wf='samukawa_flow.yml'; Days=@(25);  Times=@('20:05'); CatchUp=24;  Inputs=@{ flow='check' } }
  @{ Name='寒川 申込状況(1日5時)';      Wf='samukawa_flow.yml'; Days=@(1);   Times=@('05:10'); CatchUp=2;   Inputs=@{ flow='check' } }
  @{ Name='寒川 申込状況と足す案(毎日)'; Wf='samukawa_flow.yml'; Days=@(1..13); Times=@('20:35'); CatchUp=3; Inputs=@{ flow='check' } }
  @{ Name='寒川 申込状況と足す案(14日)'; Wf='samukawa_flow.yml'; Days=@(14); Times=@('09:05','15:05'); CatchUp=2; Inputs=@{ flow='check' } }
  @{ Name='寒川 予備を配る(14日23時)'; Wf='samukawa_flow.yml'; Days=@(14);   Times=@('23:00'); CatchUp=0.4; Inputs=@{ flow='auto'; step='final' } }
  @{ Name='寒川 最後の追加(14日)';     Wf='samukawa_flow.yml'; Days=@(14);   Times=@('23:30','23:45'); CatchUp=0.2; Inputs=@{ flow='auto'; step='last' } }
  @{ Name='落選枠の空きチェック';        Wf='lottery.yml';   Days=@();          Times=@('21:15'); CatchUp=6;     Inputs=@{} }
  @{ Name='茅ヶ崎 支払い状況(毎日)';    Wf='payment.yml';   Days=@();          Times=@('08:50'); CatchUp=10;    Inputs=@{} }
)

function Write-Log($msg) {
  $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
  Add-Content -Path $LogFile -Value $line -Encoding UTF8
  try {
    $all = Get-Content -Path $LogFile -Encoding UTF8
    if ($all.Count -gt 3000) { $all | Select-Object -Last 2000 | Set-Content -Path $LogFile -Encoding UTF8 }
  } catch {}
}

function Update-Self {
  # 1時間に1回、GitHub の main にある最新の aikido_scheduler.ps1 を取りに行き、違っていれば自分を入れ替える。
  # これで時刻表を変えても setup.ps1 をやり直さなくてよい(2026-12-02)。入れ替えた中身は次の回(10分後)から使う。
  $mark = Join-Path $Home_ 'last_update.txt'
  if ((Test-Path $mark) -and ((Get-Date) - (Get-Item $mark).LastWriteTime).TotalMinutes -lt 55) { return }
  Set-Content -Path $mark -Value (Get-Date).ToString('s')
  $me = $PSCommandPath
  if (-not $me -or -not (Test-Path $me)) { return }
  try {
    $resp  = Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -Uri "https://raw.githubusercontent.com/$Repo/main/pc/aikido_scheduler.ps1"
    $bytes = $resp.RawContentStream.ToArray()
    $new   = [Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF)
    if ($new -notmatch 'function Get-LastDue' -or $new -notmatch 'function Update-Self') { return }   # 中身が違うものは使わない
    $null  = [scriptblock]::Create($new)                                                             # 文法の確認(だめなら入れ替えない)
    $old   = [IO.File]::ReadAllText($me).TrimStart([char]0xFEFF)
    if ($new -ne $old) {
      [IO.File]::WriteAllBytes($me, $bytes)
      Write-Log '時刻表を GitHub の最新に入れ替えました(次の回から使います)'
    }
  } catch {
    Write-Log ('時刻表の更新を確かめられませんでした: {0}' -f $_.Exception.Message)
  }
}

function Get-JstNow {
  [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'Tokyo Standard Time')
}

# その処理の「いちばん最近の予定時刻」(今より前で、表の日・時刻に当たるもの)
function Get-LastDue($job, [DateTime]$now) {
  $times = $job.Times | Sort-Object -Descending
  for ($back = 0; $back -le 40; $back++) {
    $day = $now.Date.AddDays(-$back)
    if ($job.Days.Count -gt 0 -and -not ($job.Days -contains $day.Day)) { continue }
    foreach ($t in $times) {
      $h, $m = $t.Split(':')
      $due = $day.AddHours([int]$h).AddMinutes([int]$m)
      if ($due -le $now) { return $due }
    }
  }
  return $null
}

function Read-Token {
  Add-Type -AssemblyName System.Security
  $enc = [IO.File]::ReadAllBytes($KeyFile)
  $raw = [Security.Cryptography.ProtectedData]::Unprotect($enc, $null, [Security.Cryptography.DataProtectionScope]::LocalMachine)
  [Text.Encoding]::UTF8.GetString($raw)
}

function Invoke-Dispatch($token, $job) {
  $body = @{ ref = 'main' }
  if ($job.Inputs.Count -gt 0) { $body.inputs = $job.Inputs }
  $json = $body | ConvertTo-Json -Compress
  $res = Invoke-WebRequest -UseBasicParsing -Method Post `
    -Uri "https://api.github.com/repos/$Repo/actions/workflows/$($job.Wf)/dispatches" `
    -Headers @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json'; 'X-GitHub-Api-Version' = '2022-11-28' } `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($json))
  return [int]$res.StatusCode
}

# ── 本体 ─────────────────────────────────────────────
New-Item -ItemType Directory -Force -Path $Home_ | Out-Null
Update-Self
$now = Get-JstNow

$st = @{}
$first = -not (Test-Path $State)
if (-not $first) {
  try { (Get-Content -Path $State -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $st[$_.Name] = [DateTime]$_.Value } } catch { $st = @{} }
}

# 初めて動いたときは、過ぎた予定をまとめて頼まないように「済み」として記録だけする
if ($first) {
  foreach ($job in $Jobs) {
    $due = Get-LastDue $job $now
    if ($due) { $st[$job.Name] = $due }
  }
  $st.GetEnumerator() | ForEach-Object -Begin { $o = [ordered]@{} } -Process { $o[$_.Key] = $_.Value.ToString('s') } -End { $o } |
    ConvertTo-Json | Set-Content -Path $State -Encoding UTF8
  Write-Log '初回の準備をしました(これ以降の予定から頼みます)'
  return
}

$token = $null
foreach ($job in $Jobs) {
  $due = Get-LastDue $job $now
  if (-not $due) { continue }
  if ($st.ContainsKey($job.Name) -and $st[$job.Name] -ge $due) { continue }   # 頼み済み
  $late = ($now - $due).TotalHours
  if ($late -gt $job.CatchUp) {
    $st[$job.Name] = $due   # 遅すぎるので見送り(次の予定から)
    Write-Log ('見送り: {0}(予定 {1:MM/dd HH:mm}、{2:N1}時間過ぎていたため)' -f $job.Name, $due, $late)
    continue
  }
  if (-not $token) {
    try { $token = Read-Token } catch { Write-Log '鍵を読めませんでした。setup.ps1 をもう一度実行してください'; break }
  }
  try {
    $code = Invoke-Dispatch $token $job
    if ($code -eq 204) {
      $st[$job.Name] = $due
      Write-Log ('実行を頼みました: {0}(予定 {1:MM/dd HH:mm})' -f $job.Name, $due)
    } else {
      Write-Log ('頼めませんでした({0}): {1}' -f $code, $job.Name)
    }
  } catch {
    $code = $null
    try { $code = [int]$_.Exception.Response.StatusCode } catch {}
    if ($code -eq 401 -or $code -eq 403) {
      Write-Log "GitHub の鍵が使えません(期限切れ・権限不足の可能性)。新しい鍵で setup.ps1 を実行してください"
      break
    }
    Write-Log ('頼めませんでした({0}): {1}。10分後にもう一度試します' -f $code, $job.Name)
  }
  Start-Sleep -Seconds 5
}

$st.GetEnumerator() | ForEach-Object -Begin { $o = [ordered]@{} } -Process { $o[$_.Key] = $_.Value.ToString('s') } -End { $o } |
  ConvertTo-Json | Set-Content -Path $State -Encoding UTF8
