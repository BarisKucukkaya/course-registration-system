param(
    [string]$ResourceGroup = "rg-se4458-a3",
    [string]$Location = "swedencentral",
    [string]$SqlAdminLogin = "regadmin",
    [string]$AlertEmail = "",
    [switch]$SkipDatabaseSetup
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

function Read-PlainSecret($prompt) {
    $secure = Read-Host -Prompt $prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

$sqlPassword = Read-PlainSecret "SQL administrator password"
$clientIp = (Invoke-RestMethod -Uri "https://api.ipify.org").Trim()

az group create --name $ResourceGroup --location $Location | Out-Null

Write-Host "Deploying core resources"
$core = az deployment group create `
    --resource-group $ResourceGroup `
    --template-file "$root/infra/main.bicep" `
    --parameters location=$Location sqlAdminLogin=$SqlAdminLogin sqlAdminPassword=$sqlPassword clientIp=$clientIp `
    --query properties.outputs -o json | ConvertFrom-Json

$functionApp = $core.functionAppName.value

$me = az ad signed-in-user show --query id -o tsv
az role assignment create --assignee $me --role "Storage Blob Data Contributor" --scope $core.storageAccountId.value | Out-Null

if (-not $SkipDatabaseSetup) {
    Write-Host "Loading schema and sample data"
    $env:SQL_CONNECTION_STRING = "Server=tcp:$($core.sqlServerFqdn.value),1433;Database=$($core.databaseName.value);UID=$SqlAdminLogin;PWD=$sqlPassword;Encrypt=yes;TrustServerCertificate=no"
    python "$root/scripts/init_db.py" --reset --fault-table
    Remove-Item Env:SQL_CONNECTION_STRING
}

Write-Host "Publishing function code"
Push-Location $root
try { func azure functionapp publish $functionApp --python } finally { Pop-Location }

$functionKey = az functionapp keys list --resource-group $ResourceGroup --name $functionApp --query functionKeys.default -o tsv

Write-Host "Deploying workflows and event subscription"
az deployment group create `
    --resource-group $ResourceGroup `
    --template-file "$root/infra/workflows.bicep" `
    --parameters location=$Location functionAppName=$functionApp `
        storageAccountName=$($core.storageAccountName.value) systemTopicName=$($core.systemTopicName.value) `
        logAnalyticsWorkspaceId=$($core.logAnalyticsWorkspaceId.value) functionKey=$functionKey alertEmail=$AlertEmail `
    --query properties.outputs -o json

Write-Host "Storage account: $($core.storageAccountName.value)"
Write-Host "Upload requests to the 'incoming' container to start the registration workflow."
