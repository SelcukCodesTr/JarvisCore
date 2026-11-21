$files = @(
    'C:\Modeller\Ornith-1.5-122B\Ornith-1.5-122B-AD-IQ3_S-IQ3_XXS-00001-of-00002.gguf',
    'C:\Modeller\Ornith-1.5-122B\Ornith-1.5-122B-AD-IQ3_S-IQ3_XXS-00002-of-00002.gguf',
    'C:\JarvisCore\models\ornith-122b\ornith-122b-00001-of-00002.gguf',
    'C:\JarvisCore\models\ornith-122b\ornith-122b-00002-of-00002.gguf'
)
foreach ($f in $files) {
    $h = Get-FileHash -Path $f -Algorithm SHA256
    Write-Output ($h.Hash + '  ' + $f)
}
