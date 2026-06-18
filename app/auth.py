from fastapi import Depends, HTTPException, Security, status
from fastapi.security.api_key import APIKeyHeader

from app.config import CONSUMER_CONFIG

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_consumer(api_key: str = Security(api_key_header)) -> dict:
    """
    Validates X-API-Key and returns the consumer config dict.
    Raises 401 if key is absent, 403 if key is not recognised.

    Production gap: keys are loaded from env vars at startup. In production,
    use AWS Secrets Manager or HashiCorp Vault, and support key rotation
    without a service restart.
    """
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="X-API-Key header is required",
        )
    consumer = CONSUMER_CONFIG.get(api_key)
    if not consumer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key",
        )
    return consumer


def require_write(consumer: dict = Depends(get_consumer)) -> dict:
    """Additional guard for write endpoints — Finance key only."""
    if not consumer.get("can_write"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This key does not have write permission",
        )
    return consumer
