import subprocess
import sys
from .cli import main
try:
    main()
except (ValueError, OSError, subprocess.SubprocessError) as exc:
    sys.exit(f"停止：{exc}")
