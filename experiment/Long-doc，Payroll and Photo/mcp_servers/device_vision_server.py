from pathlib import Path
import sys
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from mcp_servers.build_llm_server import make_vision_server

if __name__ == '__main__':
    make_vision_server('device-vision-mcp', 'device', 'DEVICE_VISION_MODEL_ID', 'qwen-vl-max').serve_forever()
