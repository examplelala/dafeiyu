param([Parameter(Mandatory=$true)][string]$Folder)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
if (Get-Process POWERPNT -ErrorAction SilentlyContinue) { throw 'PowerPoint is in use; fixture generation skipped' }
New-Item -ItemType Directory -Path $Folder -Force | Out-Null
$app=$null
$deck=$null
try {
    $app=New-Object -ComObject PowerPoint.Application
    $app.AutomationSecurity=3
    $app.DisplayAlerts=1
    $deck=$app.Presentations.Add(0)
    $deck.PageSetup.SlideWidth=960
    $deck.PageSetup.SlideHeight=540
    foreach ($number in 1..4) {
        $slide=$deck.Slides.Add($number,12)
        $slide.Background.Fill.ForeColor.RGB=15987950
        $title=$slide.Shapes.AddTextbox(1,55,40,850,70)
        $title.TextFrame.TextRange.Text="Slide $number - layout preview"
        $title.TextFrame.TextRange.Font.Size=32
        $title.TextFrame.TextRange.Font.Color.RGB=4993335
        $shape=$slide.Shapes.AddShape(1,60,160,360,240)
        $shape.Fill.ForeColor.RGB=10053171
        $shape.TextFrame.TextRange.Text="PPT $number"
        $shape.TextFrame.TextRange.Font.Size=42
        $shape.TextFrame.TextRange.Font.Color.RGB=16777215
        $brand=Join-Path (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)) 'static\brand.png'
        [void]$slide.Shapes.AddPicture($brand,0,-1,500,150,220,220)
        $footer=$slide.Shapes.AddTextbox(1,60,460,850,40)
        $footer.TextFrame.TextRange.Text='Text, picture, background and shapes are preserved.'
        $footer.TextFrame.TextRange.Font.Size=20
    }
    $target=Join-Path $Folder 'layout-fixture.pptx'
    $deck.SaveAs($target,24)
    Write-Output '{"created":true,"slides":4}'
} finally {
    if ($deck) { $deck.Close(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($deck) }
    if ($app) { $app.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app) }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
