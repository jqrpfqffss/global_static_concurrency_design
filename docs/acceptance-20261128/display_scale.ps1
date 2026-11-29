param([int]$Percent)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$scope = [Windows.Automation.TreeScope]::Descendants
$property = [Windows.Automation.AutomationElement]::AutomationIdProperty
$scaleId = 'SystemSettings_Display_Scaling_ItemSizeOverride_ComboBox'
$condition = New-Object Windows.Automation.PropertyCondition($property, $scaleId)
$session = (Get-Process -Id $PID).SessionId
$deadline = [DateTime]::UtcNow.AddSeconds(18)
do {
    $found = @()
    foreach ($process in (Get-Process -Name SystemSettings,ApplicationFrameHost -ErrorAction SilentlyContinue)) {
        if ($process.SessionId -ne $session -or $process.MainWindowHandle -eq 0) { continue }
        $window = [Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
        $control = $window.FindFirst($scope, $condition)
        if ($control) {
            $found += [pscustomobject]@{ Window = $window; Control = $control }
        }
    }
    if ($found.Count -eq 1) { break }
    Start-Sleep -Milliseconds 250
} while ([DateTime]::UtcNow -lt $deadline)
if ($found.Count -ne 1) { throw "Open Windows Display settings. Found $($found.Count) matching scale selectors." }
$control = $found[0].Control
$selectionPattern = [Windows.Automation.SelectionPattern]::Pattern
function Read-Selection {
    $choice = $control.GetCurrentPattern($selectionPattern).Current.GetSelection()
    if ($choice.Count -ne 1 -or $choice[0].Current.Name -notmatch '^\s*(\d+)%') {
        throw 'Windows did not report a unique current display percentage.'
    }
    return [int]$Matches[1]
}
if (-not $PSBoundParameters.ContainsKey('Percent') -or (Read-Selection) -eq $Percent) {
    Read-Selection
    return
}
$expand = $control.GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern)
if ($expand.Current.ExpandCollapseState -ne [Windows.Automation.ExpandCollapseState]::Expanded) { $expand.Expand() }
try {
    $type = [Windows.Automation.AutomationElement]::ControlTypeProperty
    $item = New-Object Windows.Automation.PropertyCondition($type, [Windows.Automation.ControlType]::ListItem)
    $deadline = [DateTime]::UtcNow.AddSeconds(5)
    do {
        $items = @($found[0].Window.FindAll($scope, $item))
        $choice = @($items | Where-Object { $_.Current.Name -match '^\s*(\d+)%' -and [int]$Matches[1] -eq $Percent })
        if ($choice.Count -eq 1) { break }
        Start-Sleep -Milliseconds 100
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($choice.Count -ne 1) { throw "Windows does not offer a unique $Percent% choice on this display." }
    $choice[0].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
} finally {
    try { $expand.Collapse() } catch [System.Runtime.InteropServices.COMException] {}
}
$deadline = [DateTime]::UtcNow.AddSeconds(6)
do {
    $selected = Read-Selection
    if ($selected -eq $Percent) { $selected; return }
    Start-Sleep -Milliseconds 150
} while ([DateTime]::UtcNow -lt $deadline)
throw "Windows Display settings still shows $selected% after selecting $Percent%."
