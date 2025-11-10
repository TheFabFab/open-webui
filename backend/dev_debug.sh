export CORS_ALLOW_ORIGIN="http://localhost:5173;http://localhost:8080"
PORT="${PORT:-8080}"
# Ensure debugpy is installed in the environment
python -m pip install debugpy --quiet

# Start uvicorn under debugpy and wait for VS Code to attach
python -m debugpy --listen 0.0.0.0:5678 --wait-for-client -m uvicorn open_webui.main:app --port $PORT --host 0.0.0.0

