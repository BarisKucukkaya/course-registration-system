param(
    [string]$ResourceGroup = "rg-se4458-a3",
    [ValidateSet("Enabled", "Disabled")][string]$State = "Enabled"
)

az logic workflow update --resource-group $ResourceGroup --name la-report --state $State
