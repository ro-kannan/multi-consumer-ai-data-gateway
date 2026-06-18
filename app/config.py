from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    api_key_underwriting: str
    api_key_collections: str
    api_key_finance: str

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()

# Consumer config keyed by API key value.
# rate_limit: request cap per minute per key (slowapi format).
# can_write: whether this key can POST /loans/.
CONSUMER_CONFIG: dict[str, dict] = {
    settings.api_key_underwriting: {
        "team": "underwriting",
        "rate_limit": "100/minute",
        "can_write": False,
    },
    settings.api_key_collections: {
        "team": "collections",
        "rate_limit": "50/minute",
        "can_write": False,
    },
    settings.api_key_finance: {
        "team": "finance",
        "rate_limit": "30/minute",
        "can_write": True,
    },
}
