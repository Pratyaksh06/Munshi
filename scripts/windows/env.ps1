# Shared by the other scripts (dot-sourced).
# Where Munshi keeps its data: MUNSHI_DATA_DIR if set, else the per-user folder the app itself uses.
$script:DataDir = if ($env:MUNSHI_DATA_DIR) { $env:MUNSHI_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'munshi' }
