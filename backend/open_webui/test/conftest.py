import os
import sys

# This works on the terminal:
# cd /home/csaba/personal-assistant/open-webui/src/backend && 
#   source .venv/bin/activate && 
#   STORAGE_PROVIDER=local 
#   PYTHONPATH=.:./open_webui 
#   pytest -q -s

# Ensure the package code directory (parent of tests) is on sys.path
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

backend = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

os.chdir(backend)
os.environ["STORAGE_PROVIDER"] = "local"
os.environ["PYTHONPATH"] = ".:./open_webui"

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
