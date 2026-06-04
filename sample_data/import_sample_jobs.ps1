$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$JobsPath = Join-Path $Root 'jobs.json'
$ApiBase = $env:RECRUITMENT_AGENT_API
if (-not $ApiBase) {
  $ApiBase = 'http://127.0.0.1:8010/api'
}

$jobs = Get-Content -Raw -Encoding UTF8 $JobsPath | ConvertFrom-Json
foreach ($job in $jobs) {
  $body = @{
    job_title = $job.job_title
    job_description = $job.job_description
    requirements_text = $job.requirements_text
  } | ConvertTo-Json -Depth 8

  $created = Invoke-RestMethod -Method Post -Uri "$ApiBase/jobs" -ContentType 'application/json; charset=utf-8' -Body $body
  Write-Host "Imported job #$($created.id): $($created.job_title)"
}
