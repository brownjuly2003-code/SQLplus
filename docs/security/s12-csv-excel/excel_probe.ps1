# Opens one CSV in desktop Excel four ways and prints every cell that became a
# formula. Usage: powershell -NoProfile -File excel_probe.ps1 -Csv C:\...\probe.csv
param([string]$Csv)
$ErrorActionPreference = 'Stop'
$txt = [IO.Path]::ChangeExtension($Csv, '.txt')
Copy-Item -LiteralPath $Csv -Destination $txt -Force
$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false
$xl.DisplayAlerts = $false
$xl.AutomationSecurity = 3
$m = [Type]::Missing

function Show-Formulas($wb, $name) {
  $ws = $wb.Worksheets.Item(1)
  $ur = $ws.UsedRange
  $count = 0
  for ($r = 1; $r -le $ur.Rows.Count; $r++) {
    for ($c = 1; $c -le $ur.Columns.Count; $c++) {
      $cell = $ws.Cells.Item($r, $c)
      if ($cell.HasFormula) {
        $count++
        $row = ([string]$ws.Cells.Item($r, 1).Formula) -replace "`t", '<TAB>'
        "  row $r col ${c}: f=$($cell.Formula) v=$($cell.Text) (row starts: $row)"
      }
    }
  }
  "$name -> $count formula cell(s)"
  $wb.Close($false)
}

try {
  "Excel $($xl.Version), list separator '$($xl.International(5))'"
  foreach ($local in @($true, $false)) {
    $wb = $xl.Workbooks.Open($Csv, $m, $true, $m, $m, $m, $m, $m, $m, $m, $m, $m, $false, $local)
    Show-Formulas $wb "open .csv Local=$local"
  }
  # OpenText: Origin 65001 UTF-8, DataType 1 delimited, TextQualifier 1 double quote.
  $xl.Workbooks.OpenText($txt, 65001, 1, 1, 1, $false, $false, $true, $false, $false, $false)
  Show-Formulas $xl.ActiveWorkbook 'text import, delimiter ;'
  $xl.Workbooks.OpenText($txt, 65001, 1, 1, 1, $false, $true, $false, $false, $false, $false)
  Show-Formulas $xl.ActiveWorkbook 'text import, delimiter TAB'
} finally {
  $xl.Quit()
  [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl)
  Remove-Item -LiteralPath $txt -Force
}
