"""Run the packaged site on loopback with persistent local storage."""
import os
from pathlib import Path
import sys
import runpy
import uvicorn
from dotenv import load_dotenv

if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    runpy.run_path(str(base / "configure.py"))
    load_dotenv(base / ".env")
    if not os.getenv("LLM_MODEL"):
        os.environ.pop("LLM_MODEL", None)
    if not os.getenv("JWT_SECRET_KEY"):
        sys.exit("Set JWT_SECRET_KEY in .env before starting.")
    storage = base / "runtime"
    storage.mkdir(exist_ok=True)
    os.environ["UPLOAD_DIR"] = str(storage / "uploads")
    os.environ["EMBEDDING_PROVIDER"] = "local"
    os.environ["DEBUG"] = "false"
    os.chdir(storage)
    sys.path.insert(0, str(base / "backend"))
    print("Open http://127.0.0.1:8001 once startup completes. Ctrl+C stops FinovaX.")
    uvicorn.run("app.main:app", host="127.0.0.1", port=8001, access_log=False)
