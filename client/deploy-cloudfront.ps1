# Builds the frontend and publishes it to the S3 bucket behind CloudFront (backend/ecs-template.yaml).
# Usage (from client/):  .\deploy-cloudfront.ps1   (or -StackName <other stack>)
param(
    [string]$StackName = 'securelearn-ecs',
    [string]$Region = 'ap-southeast-1'
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Get-StackOutput([string]$Key) {
    $value = aws cloudformation describe-stacks --stack-name $StackName --region $Region `
        --query "Stacks[0].Outputs[?OutputKey=='$Key'].OutputValue" --output text
    if (-not $value -or $value -eq 'None') { throw "Stack $StackName has no output $Key (template not updated yet?)" }
    return $value
}

$bucket = Get-StackOutput 'FrontendBucketName'
$distributionId = Get-StackOutput 'DistributionId'
$siteUrl = Get-StackOutput 'FrontendUrl'

# Same origin as the page: CloudFront sends /api/* to the ALB. Process env beats .env.local in Vite.
$env:VITE_API_URL = '/api/v1'
$env:VITE_LAMBDA_API_URL = '/api/v1'
npm run build
if ($LASTEXITCODE -ne 0) { throw 'npm run build failed' }

# Hashed files never change under the same name -> cache for a year.
aws s3 sync dist/assets "s3://$bucket/assets" --region $Region --delete `
    --cache-control 'public,max-age=31536000,immutable'
if ($LASTEXITCODE -ne 0) { throw 's3 sync (assets) failed' }

# index.html and the rest must be revalidated, or users keep loading old asset names.
aws s3 sync dist "s3://$bucket" --region $Region --delete --exclude 'assets/*' `
    --cache-control 'no-cache'
if ($LASTEXITCODE -ne 0) { throw 's3 sync failed' }

aws cloudfront create-invalidation --distribution-id $distributionId --paths '/*' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'invalidation failed' }

Write-Host "Deployed. $siteUrl (invalidation takes a minute or two)"
