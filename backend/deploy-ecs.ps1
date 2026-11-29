# Builds the backend image, pushes it to the stack's ECR repository and rolls the ECS service onto it.
# Usage (from anywhere):  .\backend\deploy-ecs.ps1            (or -NoWait, -StackName <other stack>)
# Needs Docker Desktop running and the AWS CLI logged in to the account.
#
# The task definition runs :latest (ImageTag parameter), so pushing :latest and forcing a new
# deployment is enough. Each image is also tagged with the git commit, so you can roll back by
# updating the stack with ImageTag=<that tag>.
param(
    [string]$StackName = 'securelearn-ecs',
    [string]$Region = 'ap-southeast-1',
    [switch]$NoWait
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Assert-Ok([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit code $LASTEXITCODE)" }
}

function Get-StackOutput([string]$Key) {
    $value = aws cloudformation describe-stacks --stack-name $StackName --region $Region `
        --query "Stacks[0].Outputs[?OutputKey=='$Key'].OutputValue" --output text
    Assert-Ok "Reading stack output $Key"
    if (-not $value -or $value -eq 'None') { throw "Stack $StackName has no output $Key" }
    return $value
}

function Get-StackResourceId([string]$LogicalId) {
    $value = aws cloudformation describe-stack-resource --stack-name $StackName --region $Region `
        --logical-resource-id $LogicalId --query 'StackResourceDetail.PhysicalResourceId' --output text
    Assert-Ok "Reading stack resource $LogicalId"
    return $value
}

docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop and try again.' }

$repoUri = Get-StackOutput 'RepositoryUri'          # <account>.dkr.ecr.<region>.amazonaws.com/securelearn-backend
$registry = $repoUri.Split('/')[0]
$cluster = Get-StackResourceId 'Cluster'
$service = Get-StackResourceId 'Service'

# Tag = short commit, plus -dirty when there are uncommitted changes (so the tag never lies).
$commit = (git rev-parse --short HEAD).Trim()
$dirty = git status --porcelain -- .
$tag = if ($dirty) { "$commit-dirty-$(Get-Date -Format 'yyyyMMddHHmm')" } else { $commit }

Write-Host "[1/4] Logging in to $registry"
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $registry
Assert-Ok 'docker login'

Write-Host "[2/4] Building $repoUri`:$tag (Maven runs inside Docker, takes a few minutes)"
# linux/amd64 matches the task definition's CpuArchitecture X86_64
docker build --platform linux/amd64 -t "${repoUri}:$tag" -t "${repoUri}:latest" .
Assert-Ok 'docker build'

Write-Host '[3/4] Pushing'
docker push "${repoUri}:$tag";   Assert-Ok 'docker push (commit tag)'
docker push "${repoUri}:latest"; Assert-Ok 'docker push (latest)'

Write-Host "[4/4] Rolling $service onto the new image"
aws ecs update-service --cluster $cluster --service $service --force-new-deployment --region $Region | Out-Null
Assert-Ok 'ecs update-service'

if ($NoWait) {
    Write-Host "Deployment started. Image tag: $tag"
    return
}

# New task starts, passes the ALB health check, then the old one stops (up to ~10 min).
# If the new task keeps failing, the circuit breaker rolls back to the previous image by itself.
Write-Host 'Waiting for the service to become stable...'
aws ecs wait services-stable --cluster $cluster --services $service --region $Region
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Not stable yet. Check ECS -> $cluster -> $service -> Deployments, and the /ecs/securelearn-backend logs."
    exit 1
}
Write-Host "Deployed. Image tag: $tag"
