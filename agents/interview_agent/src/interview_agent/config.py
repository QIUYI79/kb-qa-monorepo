"""Small config shim so the business Agent does not read os.environ directly."""
from agent_runtime.config import get_env

__all__ = ["get_env"]