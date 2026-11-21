# Wan video zinciri: 720p/5sn bitince 480p/10sn baslat, sonra esigi geri al.
$ErrorActionPreference = "Continue"
$base = "http://127.0.0.1:8765"
$jobA = "b965e0453b05"
$prompt = "Evde yumakla oynayan turuncu ve beyaz karisimi kedi, sicak ev isigi, yakin plan, dogal hareket"
$log = "C:\JarvisCore\data\video_chain.log"

function Log($m) { "$(Get-Date -Format 'HH:mm:ss') $m" | Out-File $log -Append -Encoding utf8 }

function Post-Video($frames, $h, $w) {
    $body = @{prompt=$prompt; frames=$frames; height=$h; width=$w} | ConvertTo-Json
    return Invoke-RestMethod -Uri "$base/api/media/video" -Method Post `
        -ContentType "application/json; charset=utf-8" `
        -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 20
}

Log "Zincir basladi. JobA=$jobA"
$deadline = (Get-Date).AddHours(4)
$done = $false
$outA = "E:\JarvisCoreModels\out\video\b965e0453b05.mp4"
while ((Get-Date) -lt $deadline) {
    # Sunucu yeniden başladigi icin is kaydi kaybolmus olabilir:
    # cikti dosyasi varsa is bitmis say.
    if (Test-Path $outA) {
        $fi = Get-Item $outA
        if (((Get-Date) - $fi.LastWriteTime).TotalSeconds -gt 60) {
            Log "JobA dosyasi hazır: $($fi.Length) bayt"; $done = $true; break
        }
    }
    try {
        $j = Invoke-RestMethod -Uri "$base/api/media/video/$jobA" -TimeoutSec 15
        Log "JobA status=$($j.status) progress=$($j.progress)"
        if ($j.status -in @("done","failed","error")) { $done = ($j.status -eq "done"); break }
    } catch { Log "JobA sorgu hatasi: $($_.Exception.Message)" }
    Start-Sleep 120
}
if (-not $done) { Log "JobA zaman asimi/hata - zincir durdu"; exit 1 }
Log "JobA bitti -> JobB (480p/10sn) baslatiliyor"
Start-Sleep 30
try {
    $b = Post-Video 241 480 832
    Log "JobB: $($b | ConvertTo-Json -Compress)"
    $jobB = $b.job_id
    $outB = $b.out
    $deadline = (Get-Date).AddHours(4)
    while ((Get-Date) -lt $deadline) {
        if ($outB -and (Test-Path $outB)) {
            $fi = Get-Item $outB
            if (((Get-Date) - $fi.LastWriteTime).TotalSeconds -gt 60) {
                Log "JobB dosyasi hazır: $($fi.Length) bayt"; break
            }
        }
        try {
            $j = Invoke-RestMethod -Uri "$base/api/media/video/$jobB" -TimeoutSec 15
            Log "JobB status=$($j.status)"
            if ($j.status -in @("done","failed","error")) { break }
        } catch { Log "JobB sorgu hatasi: $($_.Exception.Message)" }
        Start-Sleep 120
    }
} catch { Log "JobB baslatma hatasi: $($_.Exception.Message)" }
try {
    Invoke-RestMethod -Uri "$base/api/settings/media" -Method Put `
        -ContentType "application/json" -Body '{"vram_min_mb":9216}' -TimeoutSec 10 | Out-Null
    Log "vram_min_mb 9216 degerine geri alindi"
} catch { Log "Esik geri alma hatasi: $($_.Exception.Message)" }
Log "Zincir tamamlandi"
