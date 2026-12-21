param(
    [string]$ResourceGroup = "rg-se4458-a3",
    [switch]$DeleteResourceGroup
)

$ErrorActionPreference = "Stop"

az logic workflow update --resource-group $ResourceGroup --name la-report --state Disabled | Out-Null
Write-Host "Scheduled report disabled"

if ($DeleteResourceGroup) {
    az group delete --name $ResourceGroup --yes --no-wait
    Write-Host "Deletion of $ResourceGroup started"
}
