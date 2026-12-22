# Import an aj-art-exim bundle into the Windows version of Play Wild (Animal Jam).
# No Python or external tools required (Windows PowerShell 5.1+).
# Run with the game CLOSED:
#   powershell -ExecutionPolicy Bypass -File .\windows-import.ps1 -Bundle .\ajpw-art-export.zip

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Bundle,
    [string]$TargetId = "",
    [ValidateSet("rename", "overwrite", "skip")][string]$OnCollision = "rename",
    [switch]$AllDrafts,
    [switch]$OverwritePaintings,
    [switch]$NoTracks,
    [switch]$DryRun,
    [string]$CryptoKey = "",
    [string]$DataDir = ""
)

try { Add-Type -AssemblyName System.IO.Compression } catch { }

$ErrorActionPreference = "Stop"

$csSource = @"
using System;
using System.Text;

public static class AjCrypto {
    const uint P1 = 0x9E3779B1u, P2 = 0x85EBCA77u, P3 = 0xC2B2AE3Du, P4 = 0x27D4EB2Fu, P5 = 0x165667B1u;

    static uint Rotl32(uint x, int r) {
        return (x << r) | (x >> (32 - r));
    }

    public static uint XxHash32(byte[] data) {
        unchecked {
            int n = data.Length, i = 0;
            uint h;
            if (n >= 16) {
                uint v1 = P1 + P2, v2 = P2, v3 = 0u, v4 = 0u - P1;
                int limit = n - 16;
                while (i <= limit) {
                    uint d1 = BitConverter.ToUInt32(data, i);
                    uint d2 = BitConverter.ToUInt32(data, i + 4);
                    uint d3 = BitConverter.ToUInt32(data, i + 8);
                    uint d4 = BitConverter.ToUInt32(data, i + 12);
                    i += 16;
                    v1 = Rotl32(v1 + d1 * P2, 13) * P1;
                    v2 = Rotl32(v2 + d2 * P2, 13) * P1;
                    v3 = Rotl32(v3 + d3 * P2, 13) * P1;
                    v4 = Rotl32(v4 + d4 * P2, 13) * P1;
                }
                h = Rotl32(v1, 1) + Rotl32(v2, 7) + Rotl32(v3, 12) + Rotl32(v4, 18);
            } else {
                h = P5;
            }
            h += (uint)n;
            while (i + 4 <= n) {
                uint k = BitConverter.ToUInt32(data, i);
                i += 4;
                h = Rotl32(h + k * P3, 17) * P4;
            }
            while (i < n) {
                h = Rotl32(h + (uint)data[i] * P5, 11) * P1;
                i++;
            }
            h ^= h >> 15;
            h *= P2;
            h ^= h >> 13;
            h *= P3;
            h ^= h >> 16;
            return h;
        }
    }

    static char[] GetCkChars(string ckB64) {
        return Encoding.UTF8.GetChars(Convert.FromBase64String(ckB64));
    }

    public static string EncKey(string name, string ckB64) {
        char[] kc = name.ToCharArray();
        char[] ckc = GetCkChars(ckB64);
        for (int i = 0; i < kc.Length; i++) {
            kc[i] = (char)(kc[i] ^ ckc[i % ckc.Length]);
        }
        return Convert.ToBase64String(Encoding.UTF8.GetBytes(new string(kc)));
    }

    public static string DecKey(string pk, string ckB64) {
        string s = Encoding.UTF8.GetString(Convert.FromBase64String(pk));
        char[] c = s.ToCharArray();
        char[] ckc = GetCkChars(ckB64);
        for (int i = 0; i < c.Length; i++) {
            c[i] = (char)(c[i] ^ ckc[i % ckc.Length]);
        }
        return new string(c);
    }

    static byte[] ValueKeyLowBytes(string kn, string ckB64) {
        char[] keyChars = kn.ToCharArray();
        char[] ckChars = GetCkChars(ckB64);
        char[] arr = new char[keyChars.Length + ckChars.Length];
        Buffer.BlockCopy(ckChars, 0, arr, 0, ckChars.Length);
        Buffer.BlockCopy(keyChars, 0, arr, ckChars.Length + 1, keyChars.Length);
        byte[] low = new byte[arr.Length];
        for (int i = 0; i < arr.Length; i++) {
            low[i] = (byte)(arr[i] & 0xFF);
        }
        return low;
    }

    public static string EncValue(byte[] pt, string kn, string ckB64) {
        byte[] ka = ValueKeyLowBytes(kn, ckB64);
        byte[] raw = new byte[pt.Length + 7];
        for (int i = 0; i < pt.Length; i++) {
            raw[i] = (byte)(pt[i] ^ ka[i % ka.Length]);
        }
        int n = pt.Length;
        raw[n] = 0x0f;
        raw[n + 1] = 0x03;
        raw[n + 2] = 0x00;
        uint h = XxHash32(pt);
        raw[n + 3] = (byte)(h & 0xFF);
        raw[n + 4] = (byte)((h >> 8) & 0xFF);
        raw[n + 5] = (byte)((h >> 16) & 0xFF);
        raw[n + 6] = (byte)((h >> 24) & 0xFF);
        return Convert.ToBase64String(raw);
    }

    public static byte[] DecValue(string pv, string kn, string ckB64) {
        byte[] raw = Convert.FromBase64String(pv);
        int n = raw.Length - 7;
        if (n < 0) throw new Exception("preference value too short");
        byte[] ka = ValueKeyLowBytes(kn, ckB64);
        byte[] pt = new byte[n];
        for (int i = 0; i < n; i++) {
            pt[i] = (byte)(raw[i] ^ ka[i % ka.Length]);
        }
        if (raw[n] != 0x0f || raw[n + 1] != 0x03 || raw[n + 2] != 0x00) {
            throw new Exception("unexpected trailer header");
        }
        uint expected = BitConverter.ToUInt32(raw, n + 3);
        if (XxHash32(pt) != expected) throw new Exception("xxhash32 mismatch");
        return pt;
    }
}
"@

Add-Type -TypeDefinition $csSource

$CryptoPrefName = "9978e9f39c218d674463dab9dc728bd6"
$RegPath = "Software\WildWorks\Animal Jam"

$tmpExtract = $null
if ($Bundle.EndsWith(".zip")) {
    $tmpExtract = Join-Path ([System.IO.Path]::GetTempPath()) ("aj_import_" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tmpExtract | Out-Null
    Expand-Archive -LiteralPath $Bundle -DestinationPath $tmpExtract -Force
    $root = $tmpExtract
} else {
    $root = $Bundle
}

try {
    $manifest = Get-Content -LiteralPath (Join-Path $root "manifest.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    $sourceId = [string]$manifest.source_id
    if ($TargetId -eq "") { $TargetId = $sourceId }
    if ($DataDir -eq "") {
        $DataDir = Join-Path $env:USERPROFILE "AppData\LocalLow\WildWorks\Animal Jam"
    }

    $reg = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($RegPath, $true)
    if ($null -eq $reg) {
        $reg = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($RegPath, $true)
    }
    if ($null -eq $reg) { throw "Unable to open or create registry key HKCU\$RegPath" }

    function Read-RegStr([string]$name) {
        $v = $reg.GetValue($name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if ($null -eq $v -or -not ($v -is [string])) { return $null }
        return [string]$v
    }

    function Write-RegStr([string]$name, [string]$val) {
        $reg.SetValue($name, $val, [Microsoft.Win32.RegistryValueKind]::String)
    }

    if ($CryptoKey -eq "") { $CryptoKey = (Read-RegStr $CryptoPrefName) }
    if ([string]::IsNullOrWhiteSpace($CryptoKey)) {
        throw "Target cryptoKey not found in HKCU\$RegPath\$CryptoPrefName. Launch Play Wild on Windows to the main screen once, or pass -CryptoKey."
    }
    $CryptoKey = $CryptoKey.Trim()

    $selfPk = [AjCrypto]::EncKey("aj-self-test", $CryptoKey)
    if ([AjCrypto]::EncKey([AjCrypto]::DecKey($selfPk, $CryptoKey), $CryptoKey) -ne $selfPk) {
        throw "Crypto key self-test failed."
    }

    if (-not (Test-Path $DataDir)) {
        New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
    }

    function Get-PaintingNames([string]$id, [int]$slot) {
        $base = "ArtStudioPainting__v2_${id}_${slot}"
        $thumb = "ArtStudioPainting__v2_${id}_Thumb_${slot}"
        return @($base, $thumb)
    }

    function Format-TrackGain($g) {
        $f = [double]$g
        if ($f -eq [math]::Floor($f)) {
            return ([int64]$f).ToString([System.Globalization.CultureInfo]::InvariantCulture)
        }
        return $f.ToString("G9", [System.Globalization.CultureInfo]::InvariantCulture)
    }

    function Build-TrackCsv($tObj) {
        $toks = New-Object System.Collections.Generic.List[string]
        $ver = 1
        if ($tObj.PSObject.Properties.Name -contains "version") { $ver = [int]$tObj.version }
        $toks.Add($ver.ToString())
        $toks.Add([string]$tObj.name_def_ids)
        $toks.Add(([int]$tObj.bpm).ToString())
        $layerCount = 0
        if ($null -ne $tObj.layers) { $layerCount = $tObj.layers.Count }
        $toks.Add($layerCount.ToString())
        $toks.Add(([int]$tObj.song_length).ToString())
        if ($null -ne $tObj.layers) {
            foreach ($layer in $tObj.layers) {
                $noteCount = 0
                if ($null -ne $layer.notes) { $noteCount = $layer.notes.Count }
                $toks.Add($noteCount.ToString())
                $toks.Add([string]$layer.patch_def_id)
                if ($null -ne $layer.notes) {
                    foreach ($n in $layer.notes) {
                        $toks.Add(([int]$n[0]).ToString())
                        $toks.Add((Format-TrackGain $n[1]))
                        $toks.Add(([int]$n[2]).ToString())
                        $toks.Add(([int]$n[3]).ToString())
                    }
                }
            }
        }
        return ($toks -join ",")
    }

    function Encode-TrackPayload([string]$csv) {
        $utf8 = [System.Text.Encoding]::UTF8.GetBytes($csv)
        $msOut = New-Object System.IO.MemoryStream
        try {
            $gz = New-Object System.IO.Compression.GZipStream($msOut, [System.IO.Compression.CompressionMode]::Compress, $true)
            try {
                $gz.Write($utf8, 0, $utf8.Length)
            } finally {
                $gz.Dispose()
            }
            $gzBytes = $msOut.ToArray()
            $lenBytes = [BitConverter]::GetBytes([int]$utf8.Length)
            if (-not [BitConverter]::IsLittleEndian) { [Array]::Reverse($lenBytes) }
            $all = New-Object byte[] ($gzBytes.Length + 4)
            [Array]::Copy($lenBytes, 0, $all, 0, 4)
            [Array]::Copy($gzBytes, 0, $all, 4, $gzBytes.Length)
            return [Convert]::ToBase64String($all)
        } finally {
            $msOut.Dispose()
        }
    }

    $occupied = @{}
    foreach ($f in [System.IO.Directory]::GetFiles($DataDir)) {
        $fn = [System.IO.Path]::GetFileName($f)
        if ($fn -match "^ArtStudioPainting__v2_$([regex]::Escape($TargetId))_(?:Thumb_)?(\d+)$") {
            $occupied[[int]$Matches[1]] = $true
        }
    }
    foreach ($vn in $reg.GetValueNames()) {
        try {
            $dk = [AjCrypto]::DecKey($vn, $CryptoKey)
            if ($dk -match "^ArtStudioPainting__v2_$([regex]::Escape($TargetId))_(?:Thumb_)?(\d+)_CheckSum$") {
                $occupied[[int]$Matches[1]] = $true
            }
        } catch { }
    }

    $srcSlots = @($manifest.paintings | ForEach-Object { [int]$_.slot })
    $srcMaxSlot = 0
    if ($srcSlots.Count -gt 0) { $srcMaxSlot = ($srcSlots | Measure-Object -Maximum).Maximum }
    $limitMax = [Math]::Max($srcMaxSlot, 16)

    $usedTargetSlots = @{}
    foreach ($k in $occupied.Keys) { $usedTargetSlots[$k] = $true }

    $slotPlan = New-Object System.Collections.ArrayList
    foreach ($p in ($manifest.paintings | Sort-Object { [int]$_.slot })) {
        $sSrc = [int]$p.slot
        $tSlot = $null
        if ($OverwritePaintings) {
            $tSlot = $sSrc
        } elseif (-not $usedTargetSlots.ContainsKey($sSrc)) {
            $tSlot = $sSrc
        } else {
            for ($c = 0; $c -le $limitMax; $c++) {
                if (-not $usedTargetSlots.ContainsKey($c)) { $tSlot = $c; break }
            }
            if ($null -eq $tSlot) {
                throw "No free painting slots within 0..$limitMax. Target slots appear full; use -OverwritePaintings or clear slots first."
            }
        }
        $usedTargetSlots[$tSlot] = $true
        $names = Get-PaintingNames $TargetId $tSlot
        [void]$slotPlan.Add(@{ item = $p; slot = $tSlot; fname = $names[0]; tname = $names[1] })
    }

    $slKn = "${TargetId}MasterblockSaveList"
    $slPk = [AjCrypto]::EncKey($slKn, $CryptoKey)
    $existingSlPv = Read-RegStr $slPk
    $targetList = New-Object System.Collections.Generic.List[string]
    if ($null -ne $existingSlPv -and $existingSlPv -ne "") {
        $slPt = [System.Text.Encoding]::UTF8.GetString([AjCrypto]::DecValue($existingSlPv, $slKn, $CryptoKey))
        foreach ($n in $slPt.Split(",")) { if ($n -ne "") { $targetList.Add($n) } }
    }

    $existingMbNames = @{}
    foreach ($n in $targetList) { $existingMbNames[$n] = $true }
    foreach ($vn in $reg.GetValueNames()) {
        try {
            $dk = [AjCrypto]::DecKey($vn, $CryptoKey)
            $prefix = "${TargetId}Masterblocks_"
            if ($dk.StartsWith($prefix)) { $existingMbNames[$dk.Substring($prefix.Length)] = $true }
        } catch { }
    }

    $mbPlan = New-Object System.Collections.ArrayList
    for ($i = 0; $i -lt $manifest.masterblocks.Count; $i++) {
        $mm = $manifest.masterblocks[$i]
        if (-not $AllDrafts -and -not $mm.in_save_list) { continue }
        $origName = [string]$mm.name
        $jname = "masterblocks\" + $i.ToString("000") + ".json"
        if ($mm.PSObject.Properties.Name -contains "file") { $jname = "masterblocks\" + $mm.file }
        $jsonPath = Join-Path $root $jname
        $jb = [System.IO.File]::ReadAllBytes($jsonPath)
        $newName = $origName
        if ($existingMbNames.ContainsKey($newName)) {
            if ($OnCollision -eq "skip") { continue }
            elseif ($OnCollision -eq "rename") {
                $baseNew = "$origName (Mac)"
                $cand = $baseNew
                $c = 2
                while ($existingMbNames.ContainsKey($cand)) { $cand = "$baseNew $c"; $c++ }
                $newName = $cand
            }
        }
        if ($newName -ne $origName) {
            $jObj = [System.Text.Encoding]::UTF8.GetString($jb) | ConvertFrom-Json
            $jObj.name = $newName
            $jb = [System.Text.Encoding]::UTF8.GetBytes(($jObj | ConvertTo-Json -Compress -Depth 100))
        }
        $kn = "${TargetId}Masterblocks_${newName}"
        $pv = [AjCrypto]::EncValue($jb, $kn, $CryptoKey)
        [void]$mbPlan.Add(@{ orig = $origName; new = $newName; kn = $kn; pv = $pv })
        $existingMbNames[$newName] = $true
    }

    $mergedList = New-Object System.Collections.Generic.List[string]
    foreach ($n in $targetList) { $mergedList.Add($n) }
    foreach ($m in $mbPlan) {
        if (-not $mergedList.Contains($m.new)) { $mergedList.Add($m.new) }
    }
    $slBytes = [System.Text.Encoding]::UTF8.GetBytes(($mergedList -join ","))
    $slPv = [AjCrypto]::EncValue($slBytes, $slKn, $CryptoKey)

    $tSlKn = "${TargetId}MusicSequencerSaveList"
    $tSlPk = [AjCrypto]::EncKey($tSlKn, $CryptoKey)
    $tSlPv = $null
    $tTargetList = New-Object System.Collections.Generic.List[string]
    $tPlan = New-Object System.Collections.ArrayList
    $existingTSlPtText = ""
    if (-not $NoTracks) {
        $existingTSlPv = Read-RegStr $tSlPk
        if ($null -ne $existingTSlPv -and $existingTSlPv -ne "") {
            $tSlPt = [System.Text.Encoding]::UTF8.GetString([AjCrypto]::DecValue($existingTSlPv, $tSlKn, $CryptoKey))
            $existingTSlPtText = $tSlPt
            foreach ($n in $tSlPt.Split(",")) { if ($n -ne "") { $tTargetList.Add($n) } }
        }
        $existingTNames = @{}
        foreach ($n in $tTargetList) { $existingTNames[$n] = $true }
        foreach ($vn in $reg.GetValueNames()) {
            try {
                $dk = [AjCrypto]::DecKey($vn, $CryptoKey)
                $tprefix = "${TargetId}MusicSequencer_"
                if ($dk.StartsWith($tprefix) -and $dk.Length -gt $tprefix.Length) {
                    $existingTNames[$dk.Substring($tprefix.Length)] = $true
                }
            } catch { }
        }

        $tManifest = @()
        if ($manifest.PSObject.Properties.Name -contains "tracks" -and $null -ne $manifest.tracks) {
            $tManifest = @($manifest.tracks)
        }
        for ($i = 0; $i -lt $tManifest.Count; $i++) {
            $tm = $tManifest[$i]
            if (-not $AllDrafts -and -not $tm.in_save_list) { continue }
            $origName = [string]$tm.name
            $tjname = "tracks\" + $i.ToString("000") + ".json"
            if ($tm.PSObject.Properties.Name -contains "file") { $tjname = "tracks\" + $tm.file }
            $tJsonPath = Join-Path $root $tjname
            $tObj = Get-Content -LiteralPath $tJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $newName = $origName
            if ($existingTNames.ContainsKey($newName)) {
                if ($OnCollision -eq "skip") { continue }
                elseif ($OnCollision -eq "rename") {
                    $baseNew = "$origName (Mac)"
                    $cand = $baseNew
                    $c = 2
                    while ($existingTNames.ContainsKey($cand)) { $cand = "$baseNew $c"; $c++ }
                    $newName = $cand
                }
            }
            $csvText = Build-TrackCsv $tObj
            $payloadB64 = Encode-TrackPayload $csvText
            $kn = "${TargetId}MusicSequencer_${newName}"
            $pv = [AjCrypto]::EncValue([System.Text.Encoding]::ASCII.GetBytes($payloadB64), $kn, $CryptoKey)
            [void]$tPlan.Add(@{ orig = $origName; new = $newName; kn = $kn; pv = $pv })
            $existingTNames[$newName] = $true
        }

        $tMergedList = New-Object System.Collections.Generic.List[string]
        foreach ($n in $tTargetList) { $tMergedList.Add($n) }
        foreach ($t in $tPlan) {
            if (-not $tMergedList.Contains($t.new)) { $tMergedList.Add($t.new) }
        }
        if (($tMergedList -join ",") -ne $existingTSlPtText -and $tMergedList.Count -gt 0) {
            $tSlBytes = [System.Text.Encoding]::UTF8.GetBytes(($tMergedList -join ","))
            $tSlPv = [AjCrypto]::EncValue($tSlBytes, $tSlKn, $CryptoKey)
        }
    }

    $summary = [ordered]@{
        target_id = $TargetId
        paintings_to_write = $slotPlan.Count
        masterblocks_to_write = $mbPlan.Count
        tracks_to_write = $tPlan.Count
        target_saves_list_length = $mergedList.Count
        target_track_saves_list_length = $(if ($NoTracks) { $null } else { $tMergedList.Count })
    }
    if ($DryRun) {
        $summary.dry_run = $true
        [PSCustomObject]$summary | ConvertTo-Json
        $reg.Close()
        return
    }

    $backupDir = Join-Path (Split-Path $DataDir -Parent) ("aj-import-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
    $undoReg = @{}
    $undoFiles = @{}

    foreach ($sp in $slotPlan) {
        $fpath = Join-Path $DataDir $sp.fname
        $tpath = Join-Path $DataDir $sp.tname
        foreach ($p in @($fpath, $tpath)) {
            if (Test-Path -LiteralPath $p) {
                if (-not $undoFiles.ContainsKey($p)) {
                    $bn = "file_" + $undoFiles.Count.ToString("0000") + ".bin"
                    Copy-Item -LiteralPath $p -Destination (Join-Path $backupDir $bn)
                    $undoFiles[$p] = $bn
                }
            } elseif (-not $undoFiles.ContainsKey($p)) {
                $undoFiles[$p] = $null
            }
        }
        Copy-Item -LiteralPath (Join-Path $root ("paintings\" + $sp.item.filename)) -Destination $fpath -Force
        if ($sp.item.thumb_filename) {
            Copy-Item -LiteralPath (Join-Path $root ("paintings\" + $sp.item.thumb_filename)) -Destination $tpath -Force
        }

        $md5 = [System.Security.Cryptography.MD5]::Create()
        try {
            $fmd5 = ([System.BitConverter]::ToString($md5.ComputeHash([System.IO.File]::ReadAllBytes($fpath)))).Replace("-", "").ToLowerInvariant()
        } finally { $md5.Dispose() }
        $fckKn = $sp.fname + "_CheckSum"
        $fckPk = [AjCrypto]::EncKey($fckKn, $CryptoKey)
        if (-not $undoReg.ContainsKey($fckPk)) { $undoReg[$fckPk] = (Read-RegStr $fckPk) }
        Write-RegStr $fckPk ([AjCrypto]::EncValue([System.Text.Encoding]::ASCII.GetBytes($fmd5), $fckKn, $CryptoKey))

        if ($sp.item.thumb_filename) {
            $md5t = [System.Security.Cryptography.MD5]::Create()
            try {
                $tmd5 = ([System.BitConverter]::ToString($md5t.ComputeHash([System.IO.File]::ReadAllBytes($tpath)))).Replace("-", "").ToLowerInvariant()
            } finally { $md5t.Dispose() }
            $tckKn = $sp.tname + "_CheckSum"
            $tckPk = [AjCrypto]::EncKey($tckKn, $CryptoKey)
            if (-not $undoReg.ContainsKey($tckPk)) { $undoReg[$tckPk] = (Read-RegStr $tckPk) }
            Write-RegStr $tckPk ([AjCrypto]::EncValue([System.Text.Encoding]::ASCII.GetBytes($tmd5), $tckKn, $CryptoKey))
        }
    }

    foreach ($m in $mbPlan) {
        $pk = [AjCrypto]::EncKey($m.kn, $CryptoKey)
        if (-not $undoReg.ContainsKey($pk)) { $undoReg[$pk] = (Read-RegStr $pk) }
        Write-RegStr $pk $m.pv
    }

    if ($null -eq $undoReg[$slPk]) { $undoReg[$slPk] = (Read-RegStr $slPk) }
    Write-RegStr $slPk $slPv

    foreach ($t in $tPlan) {
        $pk = [AjCrypto]::EncKey($t.kn, $CryptoKey)
        if (-not $undoReg.ContainsKey($pk)) { $undoReg[$pk] = (Read-RegStr $pk) }
        Write-RegStr $pk $t.pv
    }
    if (-not $NoTracks -and $null -ne $tSlPv) {
        if (-not $undoReg.ContainsKey($tSlPk)) { $undoReg[$tSlPk] = (Read-RegStr $tSlPk) }
        Write-RegStr $tSlPk $tSlPv
    }

    [ordered]@{ registry_strings = $undoReg; files = $undoFiles } |
        ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $backupDir "undo-manifest.json") -Encoding UTF8
    $reg.Flush()
    $reg.Close()

    $summary.backup_dir = $backupDir
    [PSCustomObject]$summary | ConvertTo-Json
} finally {
    if ($tmpExtract -and (Test-Path -LiteralPath $tmpExtract)) {
        Remove-Item -LiteralPath $tmpExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
}
