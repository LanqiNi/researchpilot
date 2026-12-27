"""Run the isolated demo on localhost:8766 (no real API calls)."""
import os
from pathlib import Path
import uvicorn

if __name__=="__main__":
    os.chdir(Path(__file__).resolve().parent)
    os.environ["RP_DB_PATH"]="data/demo.sqlite"
    from app.main import create_app
    from app.demo import DemoServices
    app=create_app("data/demo.sqlite",DemoServices())
    print("OFFLINE DEMO: http://127.0.0.1:8766 (synthetic records only)")
    uvicorn.run(app,host="127.0.0.1",port=8766,access_log=False)
