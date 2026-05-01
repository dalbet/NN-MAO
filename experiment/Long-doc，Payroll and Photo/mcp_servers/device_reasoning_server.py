from pathlib import Path
import sys
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from mcp_servers.build_llm_server import make_reasoning_server

if __name__ == '__main__':
    # Use ProviderClient('device') -> reads DEVICE_API_BASE_URL / DEVICE_API_KEY
    make_reasoning_server('device-reasoning-mcp', 'device', 'DEVICE_REASONING_MODEL_ID', 'MiniMax-M2.1-NVFP4').serve_forever()
