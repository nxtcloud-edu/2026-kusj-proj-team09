<#
.SYNOPSIS
  탐지 워커 Lambda zip 패키지를 만든다 (이슈 #25). 컨테이너 이미지(ECR)와 Layer는 쓰지 않는다.
.DESCRIPTION
  1. ARM64 `python3.12` 휠로 의존성을 설치한다(`--platform manylinux2014_aarch64 --python-version 3.12 --only-binary=:all:`).
     휠이 없는 패키지가 있으면 pip이 실패하므로 그 패키지를 보고한다(소스 빌드는 하지 않는다).
  2. 추론에 필요 없는 패키지(sympy 등), 테스트, 캐시, 타입 힌트, 헤더, 사용하지 않는 OCR 기본 모델을 지운다.
  3. 워커 코드(`lambda-worker/*.py`)와 모델(`lambda-worker/models`의 NER INT8, YuNet, OCR 검출·인식)을 넣는다.
  4. 압축 해제 크기를 계산해 패키지별 크기 내역을 출력한다. 250MB(262,144,000바이트)를 넘으면 zip을 만들지 않고 실패한다.
  5. 통과하면 `lambda-worker/build/lambda-worker.zip`을 만든다(커밋하지 않는다).
  배포는 `infra/scripts/deploy-lambda.ps1 -ZipPath <zip>` (#8).
.PARAMETER Python
  pip을 실행할 Python(기본: 레포의 `.venv`). pip 20.3 이상이어야 `--platform`을 쓸 수 있다.
.PARAMETER ModelDir
  모델 폴더. `ner/`, `face/`, `ocr/` 아래 파일이 필요하다(`scripts/fetch_models.py`, `scripts/export_ner_onnx.py`).
.PARAMETER Requirements
  설치할 요구사항 파일(기본: lambda-worker/requirements.txt). 버전을 바꿔 크기를 비교할 때 쓴다.
.PARAMETER SkipInstall
  이미 받은 `build/pkg`가 있으면 pip 설치를 건너뛰고 정리·크기 계산만 다시 한다.
.PARAMETER PruneOnly
  지정한 폴더에만 정리 규칙을 적용하고 끝낸다(정리 규칙이 로컬 테스트를 깨지 않는지 확인하는 용도).
.EXAMPLE
  powershell -NoProfile -File scripts/build_lambda_zip.ps1
#>
param(
    [string]$Python = '',
    [string]$ModelDir = '',
    [string]$OutDir = '',
    [string]$Requirements = '',
    [switch]$SkipInstall,
    [string]$PruneOnly = ''
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'

$Root = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $Root '.venv\Scripts\python.exe' }
if (-not $ModelDir) { $ModelDir = Join-Path $Root 'lambda-worker\models' }
if (-not $OutDir) { $OutDir = Join-Path $Root 'lambda-worker\build' }
$Pkg = Join-Path $OutDir 'pkg'
$ZipPath = Join-Path $OutDir 'lambda-worker.zip'
$UnzippedLimit = 262144000   # CodeSizeUnzipped 한도(250MB)

# 추론에 쓰지 않는 패키지. 로컬 테스트로 없어도 동작함을 확인했다(PR #25 본문).
$ExcludePackages = @(
    'sympy', 'mpmath', 'huggingface_hub', 'hf_xet', 'fsspec', 'filelock', 'anyio', 'h11',
    'httpcore2', 'httpx2', 'click', 'truststore', 'flatbuffers', 'protobuf', 'google',
    'exceptiongroup', 'tomli', 'bin', 'pyreadline3'
)
# 패키지 안에서 지울 하위 경로(패키지 루트 기준)
$ExcludeSubPaths = @(
    'rapidocr\models',                    # PP-OCRv6 기본 모델(미사용). 쓰는 모델은 models/ocr 에 따로 넣는다
    'rapidocr\inference_engine\pytorch', 'rapidocr\inference_engine\paddle',
    'rapidocr\inference_engine\openvino', 'rapidocr\inference_engine\mnn',
    'numpy\f2py', 'numpy\_core\include', 'numpy\_core\lib',
    'onnxruntime\tools', 'onnxruntime\transformers', 'onnxruntime\quantization', 'onnxruntime\datasets',
    'cv2\misc'
)
$ExcludeDirNames = @('tests', 'test', '__pycache__')
$ExcludeFilePatterns = @('*.pyi', '*.pyc', 'py.typed', '*.a', '*.lib', '*.h')
$DistInfoRemove = @('RECORD', 'INSTALLER', 'REQUESTED', 'direct_url.json')

function Remove-IfExists([string]$Path) {
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force }
}

function Invoke-Prune([string]$Dir) {
    foreach ($name in $ExcludePackages) {
        $norm = $name -replace '_', '[-_]'
        Get-ChildItem -LiteralPath $Dir -Force | Where-Object {
            $_.Name -match "^$norm(\.libs|-[0-9][^\\]*\.dist-info|\.py)?$"
        } | ForEach-Object { Remove-IfExists $_.FullName }
    }
    foreach ($sub in $ExcludeSubPaths) { Remove-IfExists (Join-Path $Dir $sub) }
    Get-ChildItem -LiteralPath $Dir -Recurse -Force -Directory -ErrorAction SilentlyContinue |
        Where-Object { $ExcludeDirNames -contains $_.Name } | ForEach-Object { Remove-IfExists $_.FullName }
    foreach ($pat in $ExcludeFilePatterns) {
        Get-ChildItem -LiteralPath $Dir -Recurse -Force -File -Filter $pat -ErrorAction SilentlyContinue |
            ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
    }
    Get-ChildItem -LiteralPath $Dir -Directory -Filter '*.dist-info' -Force | ForEach-Object {
        foreach ($f in $DistInfoRemove) { Remove-IfExists (Join-Path $_.FullName $f) }
    }
}

function Get-DirBytes([string]$Path) {
    $m = Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum
    if ($m.Sum) { return [long]$m.Sum } else { return [long]0 }
}

if ($PruneOnly) {
    Invoke-Prune (Resolve-Path -LiteralPath $PruneOnly).Path
    Write-Host "정리 완료: $PruneOnly"
    return
}

# 1. 설치
if (-not $SkipInstall) {
    # pip 22 이하는 --target 설치 때 대상(--python-version)이 아니라 실행 중인 Python으로 Requires-Python을 검사해
    # Python 3.11+ 전용 휠(onnxruntime 1.27 등)을 받지 못한다. pip 23 이상을 요구한다.
    $pipVer = ((& $Python -m pip --version --disable-pip-version-check 2>$null) | Select-Object -First 1) -replace '^pip (\d+)\..*$', '$1'
    if ([int]$pipVer -lt 23) {
        throw "pip $pipVer 은 너무 오래됐다. -Python 으로 pip 23 이상인 Python(예: py -3.12 이상)을 지정하거나 pip을 올린다."
    }
    Remove-IfExists $Pkg
    New-Item -ItemType Directory -Force -Path $Pkg | Out-Null
    $req = if ($Requirements) { $Requirements } else { Join-Path $Root 'lambda-worker\requirements.txt' }
    $pipArgs = @(
        '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '--target', $Pkg,
        '--platform', 'manylinux2014_aarch64', '--platform', 'manylinux_2_17_aarch64', '--platform', 'manylinux_2_28_aarch64',
        '--python-version', '3.12', '--implementation', 'cp', '--only-binary=:all:', '-r', $req
    )
    Write-Host 'ARM64 python3.12 휠 설치...'
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $out = & $Python @pipArgs 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0) {
        $out | Where-Object { $_ -match 'ERROR|No matching distribution|Could not find' } | ForEach-Object { Write-Host $_ }
        throw 'pip 설치 실패. 위 줄의 패키지가 aarch64 cp312 휠이 없을 수 있다(소스 빌드는 하지 않는다).'
    }
} elseif (-not (Test-Path $Pkg)) {
    throw "build/pkg 가 없다. -SkipInstall 없이 먼저 실행한다: $Pkg"
}

# 2. 정리
Write-Host '불필요 파일 정리...'
$rawBytes = Get-DirBytes $Pkg
Invoke-Prune $Pkg
# 이전 실행에서 복사한 워커 코드와 모델이 남아 있으면 지우고 다시 넣는다.
Get-ChildItem -LiteralPath $Pkg -File -Filter '*.py' | Where-Object { $_.Name -notin @() } |
    ForEach-Object { if (Test-Path (Join-Path $Root "lambda-worker\$($_.Name)")) { Remove-Item $_.FullName -Force } }
Remove-IfExists (Join-Path $Pkg 'models')

# 3. 워커 코드와 모델
Get-ChildItem -LiteralPath (Join-Path $Root 'lambda-worker') -File -Filter '*.py' |
    ForEach-Object { Copy-Item $_.FullName $Pkg }
Copy-Item -LiteralPath (Join-Path $Root 'lambda-worker\korean_regions.txt') -Destination $Pkg
$modelFiles = @(
    'ner\model_int8.onnx', 'ner\tokenizer.json', 'ner\id2label.json',
    'face\face_detection_yunet_2023mar.onnx',
    'ocr\ch_PP-OCRv5_det_mobile.onnx', 'ocr\korean_PP-OCRv5_rec_mobile.onnx'
)
foreach ($rel in $modelFiles) {
    $src = Join-Path $ModelDir $rel
    if (-not (Test-Path -LiteralPath $src)) {
        throw "모델 파일이 없다: $rel (scripts/fetch_models.py, scripts/export_ner_onnx.py 참고)"
    }
    $dst = Join-Path $Pkg ('models\' + $rel)
    New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
    Copy-Item -LiteralPath $src -Destination $dst
}

# PyTorch, Transformers 미포함 확인
$banned = @('torch', 'transformers', 'torchvision') | Where-Object { Test-Path (Join-Path $Pkg $_) }
if ($banned) { throw "금지된 패키지가 들어 있다: $($banned -join ', ')" }

# 4. 크기 내역
$total = Get-DirBytes $Pkg
Write-Host ''
Write-Host ('설치 직후 {0:N1}MB -> 정리·모델 포함 후 {1:N1}MB' -f ($rawBytes / 1MB), ($total / 1MB))
Write-Host '패키지별 크기 내역 (압축 해제 기준, 큰 순서):'
$rows = Get-ChildItem -LiteralPath $Pkg -Force | ForEach-Object {
    $bytes = if ($_.PSIsContainer) { Get-DirBytes $_.FullName } else { $_.Length }
    [pscustomobject]@{ Name = $_.Name; Bytes = $bytes }
} | Where-Object { $_.Name -notlike '*.dist-info' }
$distInfo = (Get-ChildItem -LiteralPath $Pkg -Directory -Filter '*.dist-info' | ForEach-Object { Get-DirBytes $_.FullName } | Measure-Object -Sum).Sum
$code = ($rows | Where-Object { $_.Name -like '*.py' } | Measure-Object Bytes -Sum).Sum
$rows = @($rows | Where-Object { $_.Name -notlike '*.py' }) + [pscustomobject]@{ Name = '(워커 코드 *.py)'; Bytes = [long]$code } + [pscustomobject]@{ Name = '(*.dist-info 합계)'; Bytes = [long]$distInfo }
foreach ($r in ($rows | Sort-Object Bytes -Descending | Select-Object -First 25)) {
    Write-Host ('  {0,8:N1}MB  {1}' -f ($r.Bytes / 1MB), $r.Name)
}
Write-Host ('압축 해제 합계: {0:N0}바이트 ({1:N1}MB), 한도 {2:N0}바이트' -f $total, ($total / 1MB), $UnzippedLimit)
if ($total -gt $UnzippedLimit) {
    $over = $total - $UnzippedLimit
    throw ('압축 해제 크기가 250MB 한도를 {0:N0}바이트({1:N1}MB) 넘는다. zip을 만들지 않는다. 위 내역으로 줄일 대상을 정해 보고한다.' -f $over, ($over / 1MB))
}

# 5. zip
$line = & $Python (Join-Path $Root 'scripts\zip_dir.py') $Pkg $ZipPath | Select-Object -Last 1
Write-Host "zip: $ZipPath ($line)"
