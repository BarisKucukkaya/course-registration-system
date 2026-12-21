param(
    [Parameter(Mandatory = $true)][string]$StorageAccount,
    [Parameter(Mandatory = $true)][string[]]$Files,
    [string]$Container = "incoming",
    [switch]$Parallel
)

$samples = Join-Path (Split-Path -Parent $PSScriptRoot) "samples/registrations"

$upload = {
    param($account, $container, $name, $path)
    az storage blob upload `
        --account-name $account --container-name $container `
        --name $name --file $path `
        --auth-mode login --overwrite | Out-Null
    "uploaded $name to $container"
}

if ($Parallel) {
    $jobs = foreach ($file in $Files) {
        Start-Job -ScriptBlock $upload -ArgumentList $StorageAccount, $Container, $file, (Join-Path $samples $file)
    }
    $jobs | Wait-Job | Receive-Job
    $jobs | Remove-Job
}
else {
    foreach ($file in $Files) {
        & $upload $StorageAccount $Container $file (Join-Path $samples $file)
    }
}
