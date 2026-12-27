from pathlib import Path
import os
import uvicorn

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    os.chdir(root)
    file = root / ".env"
    if file.exists():
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in {"OPENALEX_API_KEY", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_JSON_MODE", "RP_DAILY_MODEL_CALLS", "RP_DAILY_SEARCH_CALLS"}:
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    print("ResearchPilot: http://127.0.0.1:8765")
    uvicorn.run("app.main:app", host="127.0.0.1", port=8765, access_log=False)
