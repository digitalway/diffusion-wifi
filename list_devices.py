import subprocess

# Lister les devices vidéo et audio disponibles
result = subprocess.run(
    ["ffmpeg", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
    capture_output=True,
    text=True
)

print(result.stderr)
