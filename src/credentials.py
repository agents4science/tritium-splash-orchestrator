"""Credentials management for SPLASH.

Loads API keys and credentials from ~/.splash/credentials.yaml

Example credentials file:
    materials_project:
      api_key: "your-mp-api-key"

    argonne_llm:
      token_file: "/path/to/tokens.json"

    globus:
      client_id: "your-client-id"
"""

import os
from pathlib import Path

# Optional YAML support
try:
    import yaml
    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


_credentials: dict | None = None


def _find_credentials_file() -> Path | None:
    """Find credentials file in standard locations."""
    # Check environment variable first
    env_path = os.environ.get("SPLASH_CREDENTIALS")
    if env_path:
        path = Path(env_path)
        if path.exists():
            return path

    # Check home directory
    home_path = Path.home() / ".splash" / "credentials.yaml"
    if home_path.exists():
        return home_path

    # Check alternate location
    alt_path = Path.home() / ".splash" / "credentials.yml"
    if alt_path.exists():
        return alt_path

    return None


def load_credentials(reload: bool = False) -> dict:
    """Load credentials from file.

    Args:
        reload: Force reload from file

    Returns:
        Dictionary of credentials
    """
    global _credentials

    if _credentials is not None and not reload:
        return _credentials

    _credentials = {}

    creds_file = _find_credentials_file()
    if creds_file and YAML_AVAILABLE:
        try:
            with open(creds_file) as f:
                _credentials = yaml.safe_load(f) or {}
            print(f"[Credentials] Loaded from {creds_file}")
        except Exception as e:
            print(f"[Credentials] Error loading {creds_file}: {e}")

    return _credentials


def get_credential(service: str, key: str, default: str | None = None) -> str | None:
    """Get a specific credential.

    Args:
        service: Service name (e.g., 'materials_project')
        key: Key within service (e.g., 'api_key')
        default: Default value if not found

    Returns:
        Credential value or default
    """
    creds = load_credentials()
    service_creds = creds.get(service, {})
    return service_creds.get(key, default)


def get_mp_api_key() -> str | None:
    """Get Materials Project API key.

    Checks in order:
    1. MP_API_KEY environment variable
    2. credentials.yaml materials_project.api_key
    3. None (mp-api will check ~/.pmgrc.yaml)
    """
    # Environment variable takes precedence
    env_key = os.environ.get("MP_API_KEY")
    if env_key:
        return env_key

    # Check credentials file
    return get_credential("materials_project", "api_key")


def get_argonne_token_file() -> str | None:
    """Get path to Argonne LLM token file."""
    env_path = os.environ.get("ARGONNE_TOKEN_FILE")
    if env_path:
        return env_path

    return get_credential("argonne_llm", "token_file")
