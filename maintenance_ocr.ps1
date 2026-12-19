# Local receipt OCR. Windows PowerShell 5.1 + built-in Windows.Media.Ocr.
# stdout is exactly one UTF-8 JSON object; no network or cloud services.
param([Parameter(Mandatory=$true)][string]$ImagePath)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$stream = $null
$bitmap = $null
$warnings = New-Object 'System.Collections.Generic.List[string]'
$resultText = ''
$failure = $null
$stage = 'initialization'

function Wait-WinRt {
    param($Operation, [Type]$ResultType)
    $task = $script:asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $task.Wait(30000)) { throw 'Windows OCR operation timed out.' }
    return $task.Result
}
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
    $null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapTransform, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapAlphaMode, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.ExifOrientationMode, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.ColorManagementMode, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
    $script:asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    if ($null -eq $script:asTask) { throw 'Windows Runtime async adapter unavailable.' }
    $stage = 'language'
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) {
        $language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
            Where-Object { $_.LanguageTag -eq 'en-US' } | Select-Object -First 1
        if ($null -ne $language) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
        }
    }
    if ($null -eq $engine) { throw 'No usable local Windows OCR language.' }

    $stage = 'open'
    if (-not [System.IO.Path]::IsPathRooted($ImagePath)) { throw 'Absolute image path required.' }
    $fullPath = [System.IO.Path]::GetFullPath($ImagePath)
    if (-not [System.IO.File]::Exists($fullPath)) { throw 'Image unavailable.' }
    $file = Wait-WinRt ([Windows.Storage.StorageFile]::GetFileFromPathAsync($fullPath)) ([Windows.Storage.StorageFile])
    $stream = Wait-WinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $stage = 'decode'
    $decoder = Wait-WinRt ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $codecId = $decoder.DecoderInformation.CodecId
    if ($codecId -ne [Windows.Graphics.Imaging.BitmapDecoder]::JpegDecoderId -and
        $codecId -ne [Windows.Graphics.Imaging.BitmapDecoder]::PngDecoderId) {
        throw 'Only JPEG and PNG receipts are supported.'
    }
    $width = [double]$decoder.PixelWidth
    $height = [double]$decoder.PixelHeight
    $engineMax = [double][Windows.Media.Ocr.OcrEngine]::MaxImageDimension
    # Guard decompression costs before requesting pixel data. High-resolution
    # phone images within engine limits are scaled by the decoder if necessary.
    if ($width -lt 1 -or $height -lt 1 -or $width -gt $engineMax -or
        $height -gt $engineMax -or ($width * $height) -gt 60000000) {
        $stage = 'oversize'
        throw 'Image dimensions exceed safe OCR limits.'
    }
    $scale = [Math]::Min(1.0,[Math]::Min(6000.0/[Math]::Max($width,$height),[Math]::Sqrt(20000000.0/($width*$height))))
    $transform = New-Object Windows.Graphics.Imaging.BitmapTransform
    if ($scale -lt 1.0) {
        $transform.ScaledWidth = [uint32][Math]::Max(1,[Math]::Floor($width*$scale))
        $transform.ScaledHeight = [uint32][Math]::Max(1,[Math]::Floor($height*$scale))
        $transform.InterpolationMode = [Windows.Graphics.Imaging.BitmapInterpolationMode, Windows.Graphics.Imaging, ContentType=WindowsRuntime]::Fant
        $warnings.Add('Large receipt image was scaled down for local OCR; review the transcript for small-print errors.')
    }
    $bitmap = Wait-WinRt ($decoder.GetSoftwareBitmapAsync(
            [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
            [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied,
            $transform,
            [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation,
            [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage
        )) ([Windows.Graphics.Imaging.SoftwareBitmap])
    if ($bitmap.PixelWidth -gt $engineMax -or $bitmap.PixelHeight -gt $engineMax) {
        $stage = 'oversize'
        throw 'Decoded bitmap exceeds OCR limits.'
    }
    $stage = 'recognition'
    $ocr = Wait-WinRt ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    # OCR Result.Text flattens layout; joining OcrLine.Text preserves line
    # grouping for deterministic date/total/work extraction.
    $resultText = (($ocr.Lines | ForEach-Object { $_.Text }) -join "`n").Trim()
    if ([String]::IsNullOrWhiteSpace($resultText)) {
        $warnings.Add('No readable text was detected. You can keep the image and enter service details manually.')
    }
    elseif ($resultText.Length -gt 100000) {
        $resultText = $resultText.Substring(0,100000)
        $warnings.Add('OCR transcript exceeded the length limit and was truncated.')
    }
}
catch {
    $failure = switch ($stage) {
        'initialization' { 'Local Windows OCR is unavailable on this host.' }
        'language' { 'No local Windows OCR recognition language is installed.' }
        'open' { 'The uploaded image could not be opened for local OCR.' }
        'decode' { 'This image could not be decoded by Windows OCR. Try a clear JPEG or PNG.' }
        'oversize' { 'Image dimensions are too large for local OCR. Resize it to a smaller JPEG or PNG and retry.' }
        'recognition' { 'Local Windows OCR recognition failed or timed out. Review the image and enter details manually.' }
        default { 'Local OCR did not complete.' }
    }
    $warnings.Add($failure)
}
finally {
    if ($null -ne $bitmap) { try { $bitmap.Dispose() } catch {} }
    if ($null -ne $stream) { try { $stream.Dispose() } catch {} }
}
[Console]::WriteLine((ConvertTo-Json -InputObject @{text=$resultText; warnings=$warnings.ToArray()} -Depth 3 -Compress))
if ($null -ne $failure) { exit 2 }
exit 0
