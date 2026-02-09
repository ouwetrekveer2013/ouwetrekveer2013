# ==============================
# SwX Django backup script
# ==============================

$PROJECT_DIR = "\\192.168.110.28\002_Business\SwX_Dev"
$BACKUP_ROOT = "\\192.168.110.28\002_Business\SwX_Backups"

# Timestamp
$ts = Get-Date -Format "yyyyMMdd_HHmm"
$DEST = Join-Path $BACKUP_ROOT "SwX_Backup_$ts"

Write-Host "Starting backup to $DEST"

# Create destination
New-Item -ItemType Directory -Force -Path $DEST | Out-Null

# --- Code (zonder .venv)
Write-Host "Backing up code..."
Copy-Item "$PROJECT_DIR\core"        "$DEST\core"        -Recurse -Force
Copy-Item "$PROJECT_DIR\config"      "$DEST\config"      -Recurse -Force
Copy-Item "$PROJECT_DIR\templates"   "$DEST\templates"   -Recurse -Force
Copy-Item "$PROJECT_DIR\manage.py"   "$DEST\"            -Force

# --- Database
if (Test-Path "$PROJECT_DIR\db.sqlite3") {
    Write-Host "Backing up database..."
    Copy-Item "$PROJECT_DIR\db.sqlite3" "$DEST\" -Force
} else {
    Write-Host "WARNING: db.sqlite3 not found"
}

# --- Media / uploads
if (Test-Path "$PROJECT_DIR\media") {
    Write-Host "Backing up media uploads..."
    Copy-Item "$PROJECT_DIR\media" "$DEST\media" -Recurse -Force
} else {
    Write-Host "No media directory found (ok if no uploads yet)"
}

# --- requirements.txt (optioneel)
if (Test-Path "$PROJECT_DIR\requirements.txt") {
    Copy-Item "$PROJECT_DIR\requirements.txt" "$DEST\" -Force
}

Write-Host "Backup completed successfully."
Write-Host "Location: $DEST"
