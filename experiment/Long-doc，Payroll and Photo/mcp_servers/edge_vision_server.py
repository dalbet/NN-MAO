from pathlib import Path
import sys
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from mcp_servers.build_llm_server import make_vision_server

if __name__ == '__main__':
    # Use ProviderClient('edge') -> reads EDGE_API_BASE_URL / EDGE_API_KEY
    make_vision_server('edge-vision-mcp', 'edge', 'EDGE_VISION_MODEL_ID', 'qwen-vl-max').serve_forever()
